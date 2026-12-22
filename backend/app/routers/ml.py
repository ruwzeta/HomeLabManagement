import asyncio
import mimetypes
import re
import uuid
from typing import Callable, List, Optional

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import PlainTextResponse, Response, StreamingResponse

from app.context import require_node
from app.database import (
    delete_job, delete_ml, get_all_nodes, get_job, get_ml, list_ml, now_iso, save_job, save_ml,
)
from app.models import (
    Job, MLArtifact, MLDataset, MLDatasetCreate, MLPlan, MLPlanCheck, MLPlanCreate, MLRun, MLRunCreate, Node,
)
from app.services import gpu_jobs
from app.services import jobs as job_service
from app.services import ml as ml_service
from app.services.docker_ops import DockerError
from app.services.ml_planner import check_plan
from app.services.streaming import iterate_blocking

router = APIRouter(prefix="/api/ml", tags=["ML Studio"])

FINAL = ("succeeded", "failed", "cancelled")
_resume_locks: dict[str, asyncio.Lock] = {}
# Artifact types shown in the browser; anything else (HTML, SVG...) is only offered as a download.
INLINE_TYPES = {"image/png", "image/jpeg", "image/gif", "image/webp", "image/bmp", "application/json", "text/plain"}


async def _require(table: str, item_id: str, what: str):
    item = await get_ml(table, item_id)
    if not item:
        raise HTTPException(status_code=404, detail=f"{what} not found")
    return item


# ---------------------------------------------------------------------------
# Datasets
# ---------------------------------------------------------------------------

@router.get("/datasets", response_model=List[MLDataset])
async def get_datasets():
    return await list_ml("ml_datasets")


@router.post("/datasets", response_model=MLDataset)
async def create_dataset(payload: MLDatasetCreate):
    await require_node(payload.node_id)
    dataset = MLDataset(id=uuid.uuid4().hex[:10], created_at=now_iso(), **payload.model_dump())
    return await save_ml("ml_datasets", dataset)


@router.put("/datasets/{dataset_id}", response_model=MLDataset)
async def update_dataset(dataset_id: str, payload: MLDatasetCreate):
    existing: MLDataset = await _require("ml_datasets", dataset_id, "Dataset")
    await require_node(payload.node_id)
    changed = payload.model_dump() != MLDatasetCreate(**existing.model_dump()).model_dump()
    dataset = MLDataset(id=dataset_id, created_at=existing.created_at,
                        inspection=None if changed else existing.inspection, **payload.model_dump())
    return await save_ml("ml_datasets", dataset)


@router.delete("/datasets/{dataset_id}")
async def remove_dataset(dataset_id: str):
    """Forgets the dataset; its files on the node are left alone."""
    if not await delete_ml("ml_datasets", dataset_id):
        raise HTTPException(status_code=404, detail="Dataset not found")
    return {"message": "Dataset removed from HomeOrch (files on the node are untouched)"}


@router.post("/datasets/{dataset_id}/inspect", response_model=MLDataset)
async def inspect_dataset(dataset_id: str):
    """Looks at the dataset on its node: classes, images per split, label files."""
    dataset: MLDataset = await _require("ml_datasets", dataset_id, "Dataset")
    node = await require_node(dataset.node_id)
    dataset.inspection = await asyncio.to_thread(ml_service.inspect_dataset, node, dataset, now_iso())
    return await save_ml("ml_datasets", dataset)


# ---------------------------------------------------------------------------
# Plans
# ---------------------------------------------------------------------------

@router.get("/plans", response_model=List[MLPlan])
async def get_plans():
    return await list_ml("ml_plans")


@router.post("/plans", response_model=MLPlan)
async def create_plan(payload: MLPlanCreate):
    now = now_iso()
    plan = MLPlan(id=uuid.uuid4().hex[:10], created_at=now, updated_at=now, **payload.model_dump())
    return await save_ml("ml_plans", plan)


@router.put("/plans/{plan_id}", response_model=MLPlan)
async def update_plan(plan_id: str, payload: MLPlanCreate):
    existing: MLPlan = await _require("ml_plans", plan_id, "Plan")
    plan = MLPlan(id=plan_id, created_at=existing.created_at, updated_at=now_iso(), **payload.model_dump())
    return await save_ml("ml_plans", plan)


@router.delete("/plans/{plan_id}")
async def remove_plan(plan_id: str):
    if not await delete_ml("ml_plans", plan_id):
        raise HTTPException(status_code=404, detail="Plan not found")
    return {"message": "Plan deleted (its runs are kept)"}


async def _check(plan: MLPlan) -> MLPlanCheck:
    dataset = await get_ml("ml_datasets", plan.dataset_id) if plan.dataset_id else None
    return check_plan(plan, dataset, await get_all_nodes())


@router.post("/plans/check", response_model=MLPlanCheck)
async def check_draft_plan(payload: MLPlanCreate):
    """Checks an unsaved plan: layer shapes, parameters, memory, and which nodes can run it."""
    now = now_iso()
    return await _check(MLPlan(id="draft", created_at=now, updated_at=now, **payload.model_dump()))


@router.post("/plans/{plan_id}/check", response_model=MLPlanCheck)
async def check_saved_plan(plan_id: str):
    return await _check(await _require("ml_plans", plan_id, "Plan"))


# ---------------------------------------------------------------------------
# Runs
# ---------------------------------------------------------------------------

async def _refresh(run: MLRun) -> MLRun:
    node = next((n for n in await get_all_nodes() if n.id == run.node_id), None)
    job = await get_job(run.job_id)
    return await gpu_jobs.refresh_run(node, run, job) if node and job else run


@router.get("/runs", response_model=List[MLRun])
async def get_runs(plan_id: Optional[str] = None, refresh: bool = Query(default=True)):
    runs = [r for r in await list_ml("ml_runs") if not plan_id or r.plan_id == plan_id]
    if refresh:
        runs = list(await asyncio.gather(*(_refresh(r) for r in runs)))
    return runs


@router.post("/runs", response_model=MLRun)
async def create_run(payload: MLRunCreate):
    """Starts a train / val / test / predict / export container for a plan on a node.
    On an NVIDIA GPU it waits in that node's queue, and training waits for the overnight hours by default."""
    plan: MLPlan = await _require("ml_plans", payload.plan_id, "Plan")
    dataset_id = payload.dataset_id or plan.dataset_id
    dataset = await get_ml("ml_datasets", dataset_id) if dataset_id else None
    if dataset_id and not dataset:
        raise HTTPException(status_code=404, detail="Dataset not found")
    node_id = payload.node_id or (dataset.node_id if dataset else None)
    if not node_id:
        node_id = (await _check(plan)).recommended_node_id
    if not node_id:
        raise HTTPException(status_code=400, detail="Pick a node for this run.")
    node = await require_node(node_id)
    weights_run = None
    if payload.weights and payload.weights.startswith("run:"):
        weights_run = await get_ml("ml_runs", payload.weights[4:])

    run_id = uuid.uuid4().hex[:10]
    data = payload.model_dump()
    data.update(node_id=node.id, dataset_id=dataset_id,
                when=payload.when or ("overnight" if payload.kind == "train" else "now"))
    run = MLRun(
        id=run_id, job_id=run_id, created_at=now_iso(), framework=plan.framework, task=plan.task,
        name=ml_service.default_name(plan, payload.kind, payload.sahi.enabled), output_dir="", **data,
    )
    try:
        job, cfg = ml_service.build_run(run, plan, dataset, node, weights_run)
    except ml_service.MLError as e:
        raise HTTPException(status_code=400, detail=str(e))
    run.epochs = cfg["params"]["epochs"] if run.kind == "train" else None
    if not gpu_jobs.uses_queue(node, job):
        return await _start(node, job, run, lambda: ml_service.launch(node, job, run, cfg))
    try:
        await asyncio.to_thread(ml_service.write_files, node, run, cfg)
    except ml_service.MLError as e:
        raise HTTPException(status_code=400, detail=str(e))
    await gpu_jobs.enqueue(job, run, vram_gb=_vram_need(plan, run, cfg["params"]))
    return run


def _vram_need(plan: MLPlan, run: MLRun, params: dict) -> Optional[float]:
    if run.kind == "train" and params["batch"] == -1:
        return None  # it sizes the batch to the memory it finds, so it gets a card that is as free as possible
    try:
        check = check_plan(plan.model_copy(update={"params": type(plan.params)(**params)}), None, [])
    except ValueError:  # the run overrides a setting with something the estimate can't use
        return None
    return check.est_train_vram_gb if run.kind == "train" else check.est_infer_vram_gb


async def _start(node: Node, job: Job, run: MLRun, start: Callable[[], None]) -> MLRun:
    """Starts a run that doesn't wait in a GPU queue."""
    await save_job(job)
    await save_ml("ml_runs", run)
    try:
        await asyncio.to_thread(start)
        job.status = run.status = "running"
        job.started_at = now_iso()
    except Exception as e:
        job.status = run.status = "failed"
        job.error = run.error = str(e)
        run.result_loaded = True
    await save_job(job)
    await save_ml("ml_runs", run)
    return run


@router.post("/runs/{run_id}/resume", response_model=MLRun)
async def resume_run(run_id: str):
    """Continues a stopped training run from its last finished epoch, with the settings it started with."""
    # A second request waits, then finds it queued or running.
    async with _resume_locks.setdefault(run_id, asyncio.Lock()):
        return await _resume(run_id)


async def _resume(run_id: str) -> MLRun:
    run: MLRun = await _require("ml_runs", run_id, "Run")
    if run.kind != "train" or run.status not in ("cancelled", "failed"):
        raise HTTPException(status_code=409, detail="Only a training run that was stopped or failed can be resumed.")
    job = await get_job(run.job_id)
    if not job:
        raise HTTPException(status_code=409, detail="This run's job record was removed, so it can't be resumed. Start a new training run instead.")
    node = await require_node(run.node_id)
    if not await asyncio.to_thread(ml_service.has_saved_epoch, node, run):
        raise HTTPException(status_code=409, detail="There is no saved epoch to resume from. Start a new training run instead.")
    if gpu_jobs.uses_queue(node, job):
        await gpu_jobs.enqueue(job, run, vram_gb=job.queue.vram_gb if job.queue else None)
        return run
    job.status = run.status = "pending"
    job.error = run.error = job.exit_code = job.started_at = job.finished_at = run.finished_at = None
    run.summary, run.result_loaded = "", False
    return await _start(node, job, run, lambda: ml_service.launch_from_folder(node, job, run))


@router.get("/runs/{run_id}", response_model=MLRun)
async def get_run(run_id: str):
    return await _refresh(await _require("ml_runs", run_id, "Run"))


@router.get("/runs/{run_id}/logs")
async def get_run_logs(run_id: str, tail: int = Query(default=500, ge=1, le=20000), follow: bool = False):
    run: MLRun = await _require("ml_runs", run_id, "Run")
    job = await get_job(run.job_id)
    if not job:
        return PlainTextResponse("[no logs: the job record was removed]\n")
    node = await require_node(job.node_id)
    if follow:
        stream = iterate_blocking(lambda stop: job_service.follow_job_logs(node, job, tail, stop))
        return StreamingResponse(stream, media_type="text/plain")
    try:
        logs = await asyncio.to_thread(job_service.job_logs, node, job, tail)
    except DockerError as e:
        logs = f"[no logs available] {e}\n"
    return PlainTextResponse(logs)


@router.post("/runs/{run_id}/cancel", response_model=MLRun)
async def cancel_run(run_id: str):
    run: MLRun = await _require("ml_runs", run_id, "Run")
    if run.status in ("queued", "pending", "running", "unknown"):
        node = await require_node(run.node_id)
        job = await get_job(run.job_id)
        waiting = job is not None and job.status == "queued"
        if job:
            if not waiting:
                await asyncio.to_thread(job_service.cancel_job, node, job)
            job.status = "cancelled"
            job.finished_at = now_iso()
            await save_job(job)
        if not waiting:
            await asyncio.to_thread(ml_service.update_progress, node, run)
        run.status = "cancelled"
        run.finished_at = now_iso()
        run.result_loaded = True
        await save_ml("ml_runs", run)
        gpu_jobs.wake.set()
    return run


@router.delete("/runs/{run_id}")
async def remove_run(run_id: str, delete_files: bool = Query(default=False)):
    """Removes the run and its container; with delete_files, also its folder (weights, plots) on the node."""
    run: MLRun = await _require("ml_runs", run_id, "Run")
    node = next((n for n in await get_all_nodes() if n.id == run.node_id), None)
    job = await get_job(run.job_id)
    if node and job:
        try:
            await asyncio.to_thread(job_service.remove_job_container, node, job)
        except Exception:
            pass  # node offline: still allow cleaning up the record
    if delete_files:
        if not node:
            raise HTTPException(status_code=400, detail="The run's node no longer exists, so its files can't be removed.")
        image = job.image if job else ml_service.CPU_IMAGE
        await asyncio.to_thread(ml_service.delete_run_files, node, run, image)
    if job:
        await delete_job(job.id)
    await delete_ml("ml_runs", run_id)
    return {"message": f"Deleted run {run_id}"}


@router.get("/runs/{run_id}/artifacts", response_model=List[MLArtifact])
async def get_artifacts(run_id: str):
    run: MLRun = await _require("ml_runs", run_id, "Run")
    node = await require_node(run.node_id)
    return await asyncio.to_thread(ml_service.list_artifacts, node, run)


@router.get("/runs/{run_id}/files/{path:path}")
async def get_artifact(run_id: str, path: str, download: bool = False):
    """One file from the run's folder: weights, plots, predicted images, predictions.json."""
    run: MLRun = await _require("ml_runs", run_id, "Run")
    node = await require_node(run.node_id)
    try:
        data = await asyncio.to_thread(ml_service.read_artifact, node, run, path)
    except ml_service.MLError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="File not found")
    except ValueError as e:
        raise HTTPException(status_code=413, detail=str(e))
    # Run folders are written by the training container, so a file's contents can't be trusted:
    # only show types a browser can't execute inline (no HTML or SVG), and sandbox the rest.
    media = mimetypes.guess_type(path)[0] or "application/octet-stream"
    if media.startswith("text/"):
        media = "text/plain"  # csv, yaml, logs - and html, which must never render
    inline = not download and media in INLINE_TYPES
    if not inline:
        media = "application/octet-stream"
    name = re.sub(r"[^A-Za-z0-9._ -]", "_", path.rsplit("/", 1)[-1]) or "file"
    return Response(content=data, media_type=media, headers={
        "Content-Disposition": f'{"inline" if inline else "attachment"}; filename="{name}"',
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; sandbox",
    })

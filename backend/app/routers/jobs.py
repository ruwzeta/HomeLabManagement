import asyncio
import uuid
from typing import List, Optional

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import PlainTextResponse, StreamingResponse

from app.context import require_node
from app.database import delete_job, get_all_nodes, get_job, list_jobs, now_iso, save_job
from app.models import Job, JobCreate
from app.services import gaming, jobs as job_service
from app.services.docker_ops import DockerError
from app.services.streaming import iterate_blocking

router = APIRouter(prefix="/api/jobs", tags=["Jobs (training & batch)"])


async def _require_job(job_id: str) -> Job:
    job = await get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return job


async def _refresh(job: Job) -> Job:
    if job.status in ("succeeded", "failed", "cancelled"):
        return job
    node = next((n for n in await get_all_nodes() if n.id == job.node_id), None)
    if not node:
        return job
    before = job.model_dump()
    job = await asyncio.to_thread(job_service.refresh_job_status, node, job)
    if job.model_dump() != before:
        await save_job(job)
    return job


@router.get("", response_model=List[Job])
async def get_jobs(node_id: Optional[str] = None, refresh: bool = Query(default=True)):
    jobs = await list_jobs(node_id)
    if refresh:
        jobs = list(await asyncio.gather(*(_refresh(j) for j in jobs)))
    return jobs


@router.post("", response_model=Job)
async def create_job(payload: JobCreate):
    """Starts a detached container (e.g. a training run) on the chosen node."""
    node = await require_node(payload.node_id)
    if payload.gpus and not node.has_gpu:
        raise HTTPException(status_code=400, detail=f"Node '{node.name}' has no GPU configured.")
    if payload.gpus:
        await gaming.require_gpu_free_for_jobs(node)
    job_id = uuid.uuid4().hex[:10]
    job = Job(
        id=job_id,
        container_name=job_service.container_name_for(job_id),
        created_at=now_iso(),
        **payload.model_dump(),
    )
    await save_job(job)
    try:
        await asyncio.to_thread(job_service.launch_job, node, job)
        job.status = "running"
        job.started_at = now_iso()
    except Exception as e:
        job.status = "failed"
        job.error = str(e)
    await save_job(job)
    if job.status == "running" and await gaming.stop_if_gaming(node, job):
        return await _require_job(job.id)
    return job


@router.get("/{job_id}", response_model=Job)
async def get_job_detail(job_id: str):
    return await _refresh(await _require_job(job_id))


@router.get("/{job_id}/logs")
async def get_job_logs(
    job_id: str,
    tail: int = Query(default=500, ge=1, le=20000),
    follow: bool = Query(default=False),
):
    job = await _require_job(job_id)
    node = await require_node(job.node_id)
    if follow:
        stream = iterate_blocking(lambda stop: job_service.follow_job_logs(node, job, tail, stop))
        return StreamingResponse(stream, media_type="text/plain")
    try:
        logs = await asyncio.to_thread(job_service.job_logs, node, job, tail)
    except DockerError as e:
        logs = f"[no logs available] {e}\n"
    return PlainTextResponse(logs)


@router.post("/{job_id}/cancel", response_model=Job)
async def cancel_job(job_id: str):
    job = await _require_job(job_id)
    node = await require_node(job.node_id)
    if job.status in ("pending", "running", "unknown"):
        await asyncio.to_thread(job_service.cancel_job, node, job)
        job.status = "cancelled"
        job.finished_at = now_iso()
        await save_job(job)
    return job


@router.delete("/{job_id}")
async def remove_job(job_id: str):
    """Removes the job record and its container (logs are lost; mounted outputs are kept)."""
    job = await _require_job(job_id)
    node = next((n for n in await get_all_nodes() if n.id == job.node_id), None)
    if node:
        try:
            await asyncio.to_thread(job_service.remove_job_container, node, job)
        except Exception:
            pass  # node offline: still allow cleaning up the record
    await delete_job(job_id)
    return {"message": f"Deleted job {job_id}"}

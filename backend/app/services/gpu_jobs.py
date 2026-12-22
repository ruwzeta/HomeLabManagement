"""
One GPU job's way in and out of the queue: put in, started, stopped and put back.

Works the same for ML Studio runs and AI Lab jobs. Which job starts when is decided in
``gpu_queue.py``; Gaming mode (``gaming.py``) uses this to put back what it stops.
"""
import asyncio
from contextlib import suppress
from typing import Optional

from app import database as db
from app.models import Job, MLRun, Node, QueueEntry
from app.services import executor as ex, jobs as job_service, ml as ml_service

FINAL = ("succeeded", "failed", "cancelled")
ACTIVE = ("queued", "pending", "running")

# Set to have the queue looked at right away instead of at its next tick.
wake = asyncio.Event()


def uses_queue(node: Node, job: Job) -> bool:
    return bool(job.gpus) and node.gpu_vendor == "nvidia"


async def _save(job: Job, run: Optional[MLRun]) -> None:
    await db.save_job(job)
    if run:
        run.status, run.error, run.finished_at = job.status, job.error, job.finished_at
        await db.save_ml("ml_runs", run)


async def enqueue(job: Job, run: Optional[MLRun] = None, *, vram_gb: Optional[float] = None, front: bool = False) -> None:
    job.queue = QueueEntry(queued_at=db.now_iso(), training=bool(run and run.kind == "train"), vram_gb=vram_gb, front=front,
                           cards=len(run.device_used.split(",")) if run else None)
    job.status = "queued"
    job.error = job.exit_code = job.started_at = job.finished_at = None
    if run:
        run.summary, run.result_loaded = "", False
    await _save(job, run)
    wake.set()


async def mark_running(job: Job, run: Optional[MLRun]) -> None:
    job.status, job.started_at, job.error = "running", db.now_iso(), None
    await _save(job, run)


def _container(node: Node, job_id: str) -> Job:
    """Stands in for a job whose record may be gone, to reach its container."""
    return Job(id=job_id, name="-", node_id=node.id, image="-", created_at="",
               container_name=job_service.container_name_for(job_id))


async def settle_interrupted_start(node: Node, job_id: str) -> None:
    """For a job whose start was cut short, by a restart of HomeOrch or a lost connection:
    follows its container, or queues it again without one."""
    if not (job := await db.get_job(job_id)):
        return
    state = await asyncio.to_thread(job_service.refresh_job_status, node, job.model_copy(update={"started_at": None}))
    if state.status == "pending" and not state.started_at:
        return  # the node didn't answer, so its container may well be there
    job, run = await db.get_job(job_id), await db.get_ml("ml_runs", job_id)
    if not job or job.status != "pending":
        return  # cancelled or deleted while the node answered
    if state.status in ("unknown", "pending"):
        await enqueue(job, run, vram_gb=job.queue.vram_gb, front=True)
        return
    await mark_running(job, run)
    await (refresh_run(node, run, job) if run else refresh_job(node, job))  # it may have finished since


async def launch(node: Node, job_id: str, held) -> None:
    """Starts a queued job. ``held()`` tells whether Gaming mode is on, which may begin while an image is pulled."""
    # Before the job is marked pending, so that any container found for a pending job is from this start.
    try:
        await asyncio.to_thread(job_service.remove_job_container, node, _container(node, job_id))
    except ex.ExecutorError:
        return  # the node just went away; the next tick says so
    job = await db.get_job(job_id)
    if not job or job.status != "queued" or await held():
        return
    run = await db.get_ml("ml_runs", job_id)
    job.status, job.queue.problem = "pending", None
    await _save(job, run)
    error = None
    try:
        if run:
            await asyncio.to_thread(ml_service.launch_from_folder, node, job, run)
        else:
            await asyncio.to_thread(job_service.launch_job, node, job)
    except ex.ExecutorError as exc:  # the node went away, perhaps after the container started: the next tick looks
        error, status = str(exc), "pending"
    except Exception as exc:  # noqa: BLE001
        error, status = str(exc), "failed"

    # It may have been changed, cancelled or deleted while the image was pulled.
    job, run = await db.get_job(job_id), await db.get_ml("ml_runs", job_id)
    if not job or job.status == "cancelled":
        with suppress(ex.ExecutorError):
            await asyncio.to_thread(job_service.remove_job_container, node, _container(node, job_id))
        return
    if error:
        job.status = status
        if status == "pending":
            job.queue.problem = f"Couldn't start it: {error}"
        else:
            job.error, job.finished_at = error, db.now_iso()
            if run:
                run.result_loaded = True
        await _save(job, run)
        return
    await mark_running(job, run)
    if await held():
        await stop_and_requeue(node, job)


async def stop_and_requeue(node: Node, job: Job, grace: int = 10) -> bool:
    """Stops a running job and puts it back at the front of the queue.
    False when it doesn't go back: it had already finished, or it was cancelled or deleted meanwhile."""
    state = await asyncio.to_thread(job_service.refresh_job_status, node, job.model_copy())
    if state.status in FINAL:
        return False
    await asyncio.to_thread(job_service.cancel_job, node, job, grace)
    job, run = await db.get_job(job.id), await db.get_ml("ml_runs", job.id)
    if not job or job.status == "cancelled":
        return False
    if run:
        try:
            _, final = await asyncio.to_thread(ml_service.read_reports, node, run)
        except ex.ExecutorError:
            final = None
        if final and final.get("status") in ("succeeded", "failed"):
            return False  # it finished while it was being stopped; the next refresh reads the result
        await asyncio.to_thread(ml_service.update_progress, node, run)
        if (await db.get_job(job.id) or job).status == "cancelled":
            return False
    await enqueue(job, run, vram_gb=job.queue.vram_gb if job.queue else None, front=True)
    return True


async def refresh_job(node: Node, job: Job) -> Job:
    if job.status in FINAL or (job.queue and job.status in ("queued", "pending")):
        return job  # the queue itself follows a job until its container runs
    before = job.model_dump()
    job = await asyncio.to_thread(job_service.refresh_job_status, node, job)
    if job.model_dump() != before:
        current = await db.get_job(job.id)
        if not current or current.status != before["status"]:
            return current or job  # stopped, cancelled or deleted while the node answered
        await db.save_job(job)
    return job


async def refresh_run(node: Node, run: MLRun, job: Job) -> MLRun:
    """Brings a run up to date with its container and the reports in its folder."""
    if run.status in FINAL and run.result_loaded:
        return run
    job = await refresh_job(node, job)
    if job.status in ("queued", "pending"):
        return run
    before = run.model_dump()
    try:
        progress, final = await asyncio.to_thread(ml_service.read_reports, node, run)
    except ex.ExecutorError:
        return run  # node offline: keep the last known state
    run = ml_service.apply_reports(run, job, progress, final)
    if run.model_dump() != before:
        current = await db.get_ml("ml_runs", run.id)
        if not current or current.status != before["status"]:
            return current or run
        await db.save_ml("ml_runs", run)
    return run

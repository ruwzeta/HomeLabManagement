import asyncio
import os
import secrets
import tempfile
import uuid
from datetime import date, datetime
from typing import List, Optional

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse, StreamingResponse
from starlette.background import BackgroundTask

from app import database as db
from app.config import settings
from app.context import require_node
from app.models import (
    BackupJob, BackupJobCreate, BackupOverview, BackupRun, BackupSnapshot, BackupTarget, BackupTargetCreate,
    BackupTargetPublic, RestoreRequest,
)
from app.services import backup_service as svc
from app.services import restic

router = APIRouter(prefix="/api/backups", tags=["Backups"])


def _started(active: svc.ActiveRun) -> dict:
    return {"run_id": active.run.id, "node_id": active.node.id, "kind": active.run.kind}


async def _target(target_id: str) -> BackupTarget:
    target = await db.get_backup("backup_targets", target_id)
    if not target:
        raise HTTPException(status_code=404, detail="Backup target not found")
    return target


async def _job(job_id: str) -> BackupJob:
    job = await db.get_backup("backup_jobs", job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Backup job not found")
    return job


@router.get("", response_model=BackupOverview)
async def backups_overview():
    return await svc.overview()


# ---------------------------------------------------------------------------
# Targets (restic repositories)
# ---------------------------------------------------------------------------

async def _check_target(payload: BackupTargetCreate) -> None:
    await require_node(payload.node_id)
    if payload.kind == "node" and not payload.path:
        raise HTTPException(status_code=400, detail="Choose the folder on the node that holds the repository")
    if payload.kind == "rest" and not payload.url.startswith("rest:"):
        raise HTTPException(status_code=400, detail="A REST server URL looks like rest:http://host:8000/")
    if payload.kind == "s3" and not payload.url.startswith("s3:"):
        raise HTTPException(status_code=400, detail="An S3 URL looks like s3:https://s3.example.com/bucket")


@router.post("/targets", response_model=BackupTargetPublic)
async def create_target(payload: BackupTargetCreate):
    await _check_target(payload)
    now = db.now_iso()
    target = BackupTarget(**{**payload.model_dump(), "password": payload.password or secrets.token_urlsafe(24)},
                          id=f"bt-{uuid.uuid4().hex[:8]}", created_at=now, updated_at=now)
    if target.kind == "s3" and not (target.access_key_id and target.secret_access_key):
        raise HTTPException(status_code=400, detail="S3 needs an access key ID and secret")
    return BackupTargetPublic.from_target(await db.save_backup("backup_targets", target))


@router.put("/targets/{target_id}", response_model=BackupTargetPublic)
async def update_target(target_id: str, payload: BackupTargetCreate):
    existing = await _target(target_id)
    await _check_target(payload)
    data = payload.model_dump()
    # Write-only fields: empty keeps what is stored. The password of an existing repository can't change here.
    if not payload.secret_access_key:
        data["secret_access_key"] = existing.secret_access_key
    if not payload.access_key_id:
        data["access_key_id"] = existing.access_key_id
    if existing.initialized or not payload.password:
        data["password"] = existing.password
    target = existing.model_copy(update={**data, "updated_at": db.now_iso()})
    if (target.kind, target.node_id, target.path, target.url) != (existing.kind, existing.node_id, existing.path,
                                                                  existing.url):
        target.initialized, target.snapshot_count, target.last_error = False, None, None
    return BackupTargetPublic.from_target(await db.save_backup("backup_targets", target))


@router.delete("/targets/{target_id}")
async def delete_target(target_id: str):
    await _target(target_id)
    users = [j.name for j in await db.list_backups("backup_jobs") if j.target_id == target_id]
    if users:
        raise HTTPException(status_code=400, detail=f"Used by {', '.join(users)}; delete or move those jobs first")
    await db.delete_backup("backup_targets", target_id)
    return {"message": "Target removed from HomeOrch. The repository and its snapshots were not deleted."}


@router.get("/targets/{target_id}/password")
async def target_password(target_id: str):
    """The repository password: keep a copy outside HomeOrch, or the backups can't be read without it."""
    return {"password": (await _target(target_id)).password or ""}


@router.get("/targets/{target_id}/snapshots", response_model=List[BackupSnapshot])
async def target_snapshots(target_id: str):
    try:
        return await svc.snapshots(await _target(target_id))
    except restic.BackupError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@router.post("/targets/{target_id}/check")
async def check_target(target_id: str, read_data_percent: int = Query(default=0, ge=0, le=100)):
    """Verifies the repository (restic check), optionally reading back part of the data."""
    return _started(await svc.start_check(await _target(target_id), read_data_percent))


@router.post("/targets/{target_id}/restore")
async def restore_snapshot(target_id: str, body: RestoreRequest):
    return _started(await svc.start_restore(await _target(target_id), body))


# ---------------------------------------------------------------------------
# Jobs
# ---------------------------------------------------------------------------

async def _check_job(payload: BackupJobCreate) -> None:
    node = await require_node(payload.node_id)
    target = await _target(payload.target_id)
    error = restic.reachability_error(target, node, await db.get_node_by_id(target.node_id))
    if error:
        raise HTTPException(status_code=400, detail=error)
    if sum(1 for s in payload.sources if s.kind == "homeorch") > 1:
        raise HTTPException(status_code=400, detail="Add HomeOrch's database once")


@router.post("/jobs", response_model=BackupJob)
async def create_job(payload: BackupJobCreate):
    await _check_job(payload)
    now = db.now_iso()
    # Only scheduled times from now on count, so a new job doesn't run at once for today's slot.
    job = BackupJob(**payload.model_dump(), id=f"bj-{uuid.uuid4().hex[:8]}", created_at=now, updated_at=now,
                    last_scheduled_at=datetime.now().astimezone().isoformat(timespec="seconds"))
    return await db.save_backup("backup_jobs", job)


@router.put("/jobs/{job_id}", response_model=BackupJob)
async def update_job(job_id: str, payload: BackupJobCreate):
    existing = await _job(job_id)
    await _check_job(payload)
    update = {**payload.model_dump(), "updated_at": db.now_iso()}
    if payload.schedule != existing.schedule:
        update["last_scheduled_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
    job = existing.model_copy(update=update)
    job = BackupJob.model_validate(job.model_dump())
    return await db.save_backup("backup_jobs", job)


@router.delete("/jobs/{job_id}")
async def delete_job(job_id: str):
    await _job(job_id)
    await db.delete_backup("backup_jobs", job_id)
    return {"message": "Job deleted. Its snapshots stay in the repository until you remove them."}


@router.post("/jobs/{job_id}/run")
async def run_job(job_id: str):
    return _started(await svc.start_backup(await _job(job_id)))


# ---------------------------------------------------------------------------
# Runs
# ---------------------------------------------------------------------------

@router.get("/runs", response_model=List[BackupRun])
async def list_runs(job_id: Optional[str] = None, target_id: Optional[str] = None,
                    limit: int = Query(default=30, ge=1, le=200)):
    await svc.mark_interrupted()
    runs = await db.list_backup_runs(job_id=job_id, target_id=target_id, limit=limit)
    # The list leaves the logs out; GET /runs/{id} has them.
    return [r.model_copy(update={"log": ""}) for r in runs]


@router.get("/runs/{run_id}", response_model=BackupRun)
async def get_run(run_id: str):
    run = await db.get_backup_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    active = svc.get_run(run_id)
    if active and not active.done.is_set():
        run.log = "".join(active.chunks)
    return run


@router.get("/runs/{run_id}/stream")
async def stream_run(run_id: str):
    """Streams a run's log from the start. Disconnecting does not stop the run."""
    active = svc.get_run(run_id)
    if not active:
        run = await db.get_backup_run(run_id)
        if not run:
            raise HTTPException(status_code=404, detail="Run not found")
        return StreamingResponse(iter([run.log]), media_type="text/plain")

    async def generator():
        sent = 0
        while True:
            finished = active.done.is_set()
            chunks = active.chunks[sent:]
            sent += len(chunks)
            if chunks:
                yield "".join(chunks)
            if finished:
                return
            await asyncio.sleep(0.3)

    return StreamingResponse(generator(), media_type="text/plain")


@router.post("/runs/{run_id}/cancel")
async def cancel_run(run_id: str):
    if not await svc.cancel(run_id):
        raise HTTPException(status_code=404, detail="That run isn't running")
    return {"message": "Cancelling"}


# ---------------------------------------------------------------------------
# HomeOrch's own database
# ---------------------------------------------------------------------------

@router.get("/homeorch.db")
async def download_database():
    """A consistent copy of HomeOrch's database. It holds SSH passwords, API keys and backup
    passwords, so keep it somewhere safe."""
    fd, path = tempfile.mkstemp(prefix="homeorch-export-", suffix=".db", dir=settings.data_dir)
    os.close(fd)
    await db.snapshot_database(path)
    return FileResponse(path, media_type="application/octet-stream",
                        filename=f"homeorch-{date.today().isoformat()}.db",
                        background=BackgroundTask(os.remove, path))

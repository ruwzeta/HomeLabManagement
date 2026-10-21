import asyncio
from typing import List, Optional

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import StreamingResponse

from app.context import require_node
from app.database import get_update_state, list_update_runs, save_update_state
from app.models import NodeUpdateOverview, NodeUpdateState, PrepareUpdatesRequest, UpdatePolicy, UpdateRun
from app.services import update_service as svc

router = APIRouter(prefix="/api/updates", tags=["OS updates"])


def _started(active: svc.ActiveRun) -> dict:
    return {"run_id": active.run.id, "node_id": active.node.id, "kind": active.run.kind}


@router.get("", response_model=List[NodeUpdateOverview])
async def updates_overview():
    return await svc.overview()


@router.get("/history", response_model=List[UpdateRun])
async def update_history(node_id: Optional[str] = None, limit: int = Query(default=20, ge=1, le=200)):
    return await list_update_runs(node_id, limit)


@router.post("/check-all", response_model=List[NodeUpdateOverview])
async def check_all():
    """Checks every eligible node, one after another."""
    for row in await svc.overview():
        if row.eligible and not row.busy:
            try:
                await svc.run_check(await require_node(row.node_id))
            except svc.UpdateBusyError:
                pass
    return await svc.overview()


@router.get("/nodes/{node_id}", response_model=NodeUpdateState)
async def node_update_state(node_id: str):
    await require_node(node_id)
    return await get_update_state(node_id)


@router.post("/nodes/{node_id}/check", response_model=NodeUpdateState)
async def check_node(node_id: str):
    return await svc.run_check(await require_node(node_id))


@router.put("/nodes/{node_id}/policy", response_model=NodeUpdateState)
async def set_policy(node_id: str, policy: UpdatePolicy):
    await require_node(node_id)
    state = await get_update_state(node_id)
    state.policy = policy
    return await save_update_state(state)


@router.post("/nodes/{node_id}/prepare", response_model=NodeUpdateState)
async def prepare_node(node_id: str, body: PrepareUpdatesRequest):
    return await svc.prepare(await require_node(node_id), body.sudo_password or None)


@router.post("/nodes/{node_id}/apply")
async def apply_updates(node_id: str, reboot: bool = Query(default=False)):
    """Starts installing updates in the background; follow it with /runs/{run_id}/stream."""
    return _started(await svc.start_apply(await require_node(node_id), "manual", allow_reboot=reboot))


@router.post("/nodes/{node_id}/reboot")
async def reboot_node(node_id: str):
    return _started(await svc.start_reboot(await require_node(node_id)))


@router.get("/runs/{run_id}/stream")
async def stream_run(run_id: str):
    """Streams a background run's log from the start. Disconnecting does not stop the run."""
    active = svc.get_run(run_id)
    if not active:
        raise HTTPException(status_code=404, detail="Run not found (it may have finished long ago).")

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

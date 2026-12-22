from typing import List

from fastapi import APIRouter, HTTPException

from app.context import require_node
from app.models import GamingNode, GamingState, GpuNode, QueueChange, QueueSettings, QueueView
from app.routers.llm import _all_endpoints
from app.services import gaming, gpu_queue, host_agent

router = APIRouter(prefix="/api/gpu", tags=["GPU"])


@router.get("", response_model=List[GpuNode])
async def gpu_overview(retry: bool = False):
    """Every NVIDIA GPU in the fleet: load, memory, temperature and what is running on it."""
    if retry:
        host_agent.forget_gpu_failure()
    return await gaming.overview(await _all_endpoints())


@router.get("/gaming", response_model=List[GamingNode])
async def gaming_overview():
    return await gaming.gaming_nodes()


@router.get("/queue", response_model=QueueView)
async def queue_overview():
    """The jobs waiting for or running on an NVIDIA GPU, in the order they get it."""
    return await gpu_queue.view()


@router.put("/queue/settings", response_model=QueueSettings)
async def change_queue_settings(payload: QueueSettings):
    if payload.start == payload.end:
        raise HTTPException(status_code=422, detail="The overnight hours need a different start and end.")
    return await gpu_queue.save_settings(payload)


@router.post("/queue/{job_id}/when", response_model=QueueView)
async def change_when(job_id: str, payload: QueueChange):
    """Lets a waiting job start now instead of overnight or the other way round. For training that is
    running, "now" means it isn't paused when the overnight hours end."""
    if not await gpu_queue.set_when(job_id, payload.when):
        raise HTTPException(status_code=409, detail="This job isn't in the GPU queue any more.")
    return await gpu_queue.view()


@router.post("/{node_id}/gaming/start", response_model=GamingState)
async def start_gaming(node_id: str):
    """Stops the node's GPU jobs and services, and holds the GPU queue until Gaming mode ends."""
    return await gaming.start(await require_node(node_id), await _all_endpoints())


@router.post("/{node_id}/gaming/end", response_model=GamingState)
async def end_gaming(node_id: str):
    return await gaming.end(await require_node(node_id))


@router.post("/{node_id}/gaming/dismiss", response_model=GamingState)
async def dismiss_gaming(node_id: str):
    await require_node(node_id)
    return await gaming.dismiss(node_id)

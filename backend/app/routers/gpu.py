from typing import List

from fastapi import APIRouter

from app.context import require_node
from app.models import GamingNode, GamingState, GpuNode
from app.routers.llm import _all_endpoints
from app.services import gaming, host_agent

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


@router.post("/{node_id}/gaming/start", response_model=GamingState)
async def start_gaming(node_id: str):
    """Stops the node's GPU jobs and services, and holds new GPU jobs until Gaming mode ends."""
    return await gaming.start(await require_node(node_id), await _all_endpoints())


@router.post("/{node_id}/gaming/end", response_model=GamingState)
async def end_gaming(node_id: str):
    return await gaming.end(await require_node(node_id))


@router.post("/{node_id}/gaming/dismiss", response_model=GamingState)
async def dismiss_gaming(node_id: str):
    await require_node(node_id)
    return await gaming.dismiss(node_id)

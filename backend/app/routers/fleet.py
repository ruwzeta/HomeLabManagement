import asyncio
from typing import List

from fastapi import APIRouter

from app.database import get_all_nodes
from app.models import HostMetrics
from app.services import docker_ops

router = APIRouter(prefix="/api/fleet", tags=["Fleet"])


@router.get("/metrics", response_model=List[HostMetrics])
async def fleet_metrics():
    """Live load / memory / disk / GPU metrics for every node, gathered in parallel."""
    nodes = await get_all_nodes()

    async def one(node):
        try:
            return await asyncio.wait_for(asyncio.to_thread(docker_ops.host_metrics, node), timeout=20)
        except asyncio.TimeoutError:
            return HostMetrics(node_id=node.id, reachable=False, error="Timed out")

    return await asyncio.gather(*(one(n) for n in nodes))

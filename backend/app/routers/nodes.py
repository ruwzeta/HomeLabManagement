import asyncio
import uuid
from typing import List

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import PlainTextResponse, StreamingResponse

from app.context import require_node
from app.database import delete_node, get_all_nodes, now_iso, save_node
from app.models import (
    ContainerInfo,
    ContainerStats,
    DiscoveredFacts,
    HostMetrics,
    Node,
    NodeCreate,
    NodePublic,
    SSHTestResult,
)
from app.services import docker_ops
from app.services.streaming import iterate_blocking

router = APIRouter(prefix="/api/nodes", tags=["Nodes"])


@router.get("", response_model=List[NodePublic])
async def list_nodes():
    return [NodePublic.from_node(n) for n in await get_all_nodes()]


@router.get("/{node_id}", response_model=NodePublic)
async def get_node(node_id: str):
    return NodePublic.from_node(await require_node(node_id))


@router.post("", response_model=NodePublic)
async def create_node(payload: NodeCreate):
    node = Node(id=f"node-{uuid.uuid4().hex[:8]}", **payload.model_dump())
    return NodePublic.from_node(await save_node(node))


@router.put("/{node_id}", response_model=NodePublic)
async def update_node(node_id: str, payload: NodeCreate):
    existing = await require_node(node_id)
    data = payload.model_dump()
    if not data.get("ssh_password"):
        # The API never returns the password, so an empty value means "unchanged".
        data["ssh_password"] = existing.ssh_password
    updated = Node(
        id=node_id,
        status=existing.status,
        docker_version=existing.docker_version,
        containers_running=existing.containers_running,
        last_checked=existing.last_checked,
        **data,
    )
    return NodePublic.from_node(await save_node(updated))


@router.delete("/{node_id}")
async def remove_node(node_id: str):
    if not await delete_node(node_id):
        raise HTTPException(status_code=404, detail="Node not found")
    return {"message": "Node deleted successfully"}


# ---------------------------------------------------------------------------
# Connectivity, discovery, metrics
# ---------------------------------------------------------------------------

@router.post("/{node_id}/test-ssh", response_model=SSHTestResult)
async def test_connection(node_id: str):
    node = await require_node(node_id)
    result = await asyncio.to_thread(docker_ops.test_connection, node)
    node.status = "online" if result.success else "offline"
    node.last_checked = now_iso()
    if result.success:
        node.docker_version = result.docker_version
    await save_node(node)
    return result


@router.post("/{node_id}/discover")
async def discover_hardware(node_id: str):
    """Detects CPU cores, RAM, disk and GPUs on the node and updates its record."""
    node = await require_node(node_id)
    facts: DiscoveredFacts = await asyncio.to_thread(docker_ops.discover_facts, node)
    docker_ops.apply_facts(node, facts)
    node.status = "online"
    node.last_checked = now_iso()
    await save_node(node)
    return {"node": NodePublic.from_node(node), "facts": facts}


@router.get("/{node_id}/metrics", response_model=HostMetrics)
async def node_metrics(node_id: str):
    node = await require_node(node_id)
    metrics = await asyncio.to_thread(docker_ops.host_metrics, node)
    new_status = "online" if metrics.reachable else "offline"
    if node.status != new_status or (metrics.containers_running is not None
                                     and metrics.containers_running != node.containers_running):
        node.status = new_status
        if metrics.containers_running is not None:
            node.containers_running = metrics.containers_running
        node.last_checked = now_iso()
        await save_node(node)
    return metrics


# ---------------------------------------------------------------------------
# Containers
# ---------------------------------------------------------------------------

@router.get("/{node_id}/containers")
async def get_containers(node_id: str, all: bool = Query(default=True)):
    node = await require_node(node_id)
    containers: List[ContainerInfo] = await asyncio.to_thread(docker_ops.list_containers, node, all)
    running = sum(1 for c in containers if c.state == "running")
    if node.containers_running != running or node.status != "online":
        node.containers_running = running
        node.status = "online"
        node.last_checked = now_iso()
        await save_node(node)
    return {"containers": containers, "count": len(containers), "running": running}


@router.post("/{node_id}/containers/{ref}/{action}")
async def run_container_action(node_id: str, ref: str, action: str):
    node = await require_node(node_id)
    output = await asyncio.to_thread(docker_ops.container_action, node, ref, action)
    return {"message": f"{action} {ref}: ok", "output": output}


@router.delete("/{node_id}/containers/{ref}")
async def delete_container(node_id: str, ref: str, force: bool = Query(default=False)):
    node = await require_node(node_id)
    await asyncio.to_thread(docker_ops.remove_container, node, ref, force)
    return {"message": f"Removed {ref}"}


@router.get("/{node_id}/containers/{ref}/logs")
async def get_container_logs(
    node_id: str,
    ref: str,
    tail: int = Query(default=200, ge=1, le=10000),
    follow: bool = Query(default=False),
):
    node = await require_node(node_id)
    docker_ops.validate_container_ref(ref)
    if follow:
        stream = iterate_blocking(lambda stop: docker_ops.follow_container_logs(node, ref, tail, stop))
        return StreamingResponse(stream, media_type="text/plain")
    logs = await asyncio.to_thread(docker_ops.container_logs, node, ref, tail)
    return PlainTextResponse(logs)


@router.get("/{node_id}/stats", response_model=List[ContainerStats])
async def get_container_stats(node_id: str):
    node = await require_node(node_id)
    return await asyncio.to_thread(docker_ops.container_stats, node)


@router.get("/{node_id}/images")
async def get_images(node_id: str):
    node = await require_node(node_id)
    return await asyncio.to_thread(docker_ops.list_images, node)

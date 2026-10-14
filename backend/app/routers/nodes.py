import uuid
from typing import List
from fastapi import APIRouter, HTTPException
from app.models import Node, NodeCreate, SSHTestResult
from app.database import get_all_nodes, get_node_by_id, save_node, delete_node
from app.services.ssh_runner import test_node_ssh, get_remote_containers_info

router = APIRouter(prefix="/api/nodes", tags=["Nodes"])

@router.get("", response_model=List[Node])
async def list_nodes():
    return await get_all_nodes()

@router.get("/{node_id}", response_model=Node)
async def get_node(node_id: str):
    node = await get_node_by_id(node_id)
    if not node:
        raise HTTPException(status_code=404, detail="Node not found")
    return node

@router.post("", response_model=Node)
async def create_node(payload: NodeCreate):
    node_id = f"node-{uuid.uuid4().hex[:8]}"
    node = Node(
        id=node_id,
        **payload.model_dump()
    )
    return await save_node(node)

@router.put("/{node_id}", response_model=Node)
async def update_node(node_id: str, payload: NodeCreate):
    existing = await get_node_by_id(node_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Node not found")
    
    updated = Node(
        id=node_id,
        status=existing.status,
        docker_version=existing.docker_version,
        containers_running=existing.containers_running,
        last_checked=existing.last_checked,
        **payload.model_dump()
    )
    return await save_node(updated)

@router.delete("/{node_id}")
async def remove_node(node_id: str):
    success = await delete_node(node_id)
    if not success:
        raise HTTPException(status_code=404, detail="Node not found")
    return {"message": "Node deleted successfully"}

@router.post("/{node_id}/test-ssh", response_model=SSHTestResult)
async def test_ssh(node_id: str):
    node = await get_node_by_id(node_id)
    if not node:
        raise HTTPException(status_code=404, detail="Node not found")
    
    result = test_node_ssh(node)
    
    # Update node status in database
    if result.success:
        node.status = "online"
        node.docker_version = result.docker_version
    else:
        node.status = "offline"
    
    await save_node(node)
    return result

@router.get("/{node_id}/containers")
async def get_containers(node_id: str):
    node = await get_node_by_id(node_id)
    if not node:
        raise HTTPException(status_code=404, detail="Node not found")
    
    containers = get_remote_containers_info(node)
    node.containers_running = len(containers)
    await save_node(node)
    return {"containers": containers, "count": len(containers)}

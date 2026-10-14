import io
import zipfile
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import StreamingResponse, Response
from app.models import Node
from app.database import get_all_nodes, get_node_by_id, get_all_allocations
from app.services.compose_gen import generate_node_compose
from app.services.ssh_runner import execute_remote_deploy_stream

router = APIRouter(prefix="/api/deploy", tags=["Deployment"])

@router.get("/preview/{node_id}")
async def preview_node_stack(node_id: str):
    node = await get_node_by_id(node_id)
    if not node:
        raise HTTPException(status_code=404, detail="Node not found")
        
    all_nodes = await get_all_nodes()
    allocations = await get_all_allocations()
    
    compose_yaml, env_content = generate_node_compose(node, all_nodes, allocations)
    
    return {
        "node_id": node.id,
        "node_name": node.name,
        "os_type": node.os_type,
        "deploy_dir": node.deploy_dir,
        "compose_yaml": compose_yaml,
        "env_content": env_content
    }

@router.get("/execute/{node_id}/stream")
async def execute_deploy_stream(node_id: str, pull: bool = Query(default=True)):
    """
    Streams deployment progress via text/event-stream / chunked transfer.
    """
    node = await get_node_by_id(node_id)
    if not node:
        raise HTTPException(status_code=404, detail="Node not found")

    all_nodes = await get_all_nodes()
    allocations = await get_all_allocations()
    compose_yaml, env_content = generate_node_compose(node, all_nodes, allocations)

    async def log_generator():
        async for chunk in execute_remote_deploy_stream(node, compose_yaml, env_content, pull=pull):
            yield chunk

    return StreamingResponse(log_generator(), media_type="text/plain")

@router.get("/export-all")
async def export_all_stacks():
    """
    Exports a zip archive containing docker-compose.yml and .env for every node in the homelab.
    """
    all_nodes = await get_all_nodes()
    allocations = await get_all_allocations()
    
    zip_buffer = io.BytesIO()
    with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zip_file:
        for node in all_nodes:
            compose_yaml, env_content = generate_node_compose(node, all_nodes, allocations)
            folder_name = f"{node.os_type}_{node.name.replace(' ', '_').lower()}"
            zip_file.writestr(f"{folder_name}/docker-compose.yml", compose_yaml)
            zip_file.writestr(f"{folder_name}/.env", env_content)
            
        # Add a README.md
        readme = (
            "# HomeOrch Multi-Node Homelab Deployment\n\n"
            "This bundle contains tailored Docker Compose stacks for each of your homelab nodes.\n\n"
            "## Deploying to a Node:\n"
            "1. Copy the contents of the node folder to your node (e.g. `scp -r ubuntu_server_01/* user@192.168.1.101:/opt/homelab/`)\n"
            "2. SSH into the node: `ssh user@<node_ip>`\n"
            "3. Run: `docker compose pull && docker compose up -d`\n"
        )
        zip_file.writestr("README.md", readme)
        
    zip_buffer.seek(0)
    return Response(
        content=zip_buffer.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": "attachment; filename=homelab-stacks.zip"}
    )

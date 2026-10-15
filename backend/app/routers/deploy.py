import io
import uuid
import zipfile
from typing import List, Optional

from fastapi import APIRouter, Query
from fastapi.responses import Response, StreamingResponse

from app.context import build_render_context, require_node
from app.database import list_deployment_logs, now_iso, save_deployment_log
from app.models import DeploymentLog, Node
from app.services.compose_gen import generate_node_compose
from app.services.deployer import deploy_stack, stop_stack
from app.services.streaming import iterate_blocking

router = APIRouter(prefix="/api/deploy", tags=["Deployment"])


@router.get("/preview/{node_id}")
async def preview_node_stack(node_id: str):
    node = await require_node(node_id)
    ctx = await build_render_context()
    compose_yaml, env_content, warnings = generate_node_compose(node, ctx)
    return {
        "node_id": node.id,
        "node_name": node.name,
        "os_type": node.os_type,
        "deploy_dir": node.deploy_dir,
        "compose_yaml": compose_yaml,
        "env_content": env_content,
        "warnings": warnings,
    }


def _recorded_stream(node: Node, action: str, factory):
    """Streams the operation's output and stores it in the deployment history."""
    async def generator():
        chunks: List[str] = []
        status = "error"
        try:
            async for chunk in iterate_blocking(factory):
                chunks.append(chunk)
                if chunk.startswith("\n[SUCCESS]"):
                    status = "success"
                yield chunk
        except Exception as e:  # surface unexpected failures in the terminal
            msg = f"\n[EXCEPTION] {e}\n"
            chunks.append(msg)
            yield msg
        finally:
            try:
                await save_deployment_log(DeploymentLog(
                    id=uuid.uuid4().hex,
                    node_id=node.id,
                    created_at=now_iso(),
                    status=status,
                    action=action,
                    log_output="".join(chunks)[-200_000:],
                ))
            except Exception:  # client went away mid-save; history is best effort
                pass
    return StreamingResponse(generator(), media_type="text/plain")


@router.get("/execute/{node_id}/stream")
async def execute_deploy_stream(node_id: str, pull: bool = Query(default=True)):
    node = await require_node(node_id)
    ctx = await build_render_context()
    compose_yaml, env_content, _ = generate_node_compose(node, ctx)
    return _recorded_stream(node, "up", lambda stop: deploy_stack(node, compose_yaml, env_content, pull, stop))


@router.get("/stop/{node_id}/stream")
async def stop_deploy_stream(node_id: str):
    node = await require_node(node_id)
    return _recorded_stream(node, "down", lambda stop: stop_stack(node, stop))


@router.get("/history", response_model=List[DeploymentLog])
async def deployment_history(node_id: Optional[str] = None, limit: int = Query(default=20, ge=1, le=200)):
    return await list_deployment_logs(node_id, limit)


@router.get("/export-all")
async def export_all_stacks():
    """Zip archive with docker-compose.yml and .env for every node."""
    ctx = await build_render_context()
    zip_buffer = io.BytesIO()
    with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zip_file:
        for node in ctx.nodes:
            compose_yaml, env_content, _ = generate_node_compose(node, ctx)
            folder = f"{node.os_type}_{node.name.replace(' ', '_').replace('/', '_').lower()}"
            zip_file.writestr(f"{folder}/docker-compose.yml", compose_yaml)
            zip_file.writestr(f"{folder}/.env", env_content)
        zip_file.writestr("README.md", (
            "# HomeOrch Multi-Node Homelab Deployment\n\n"
            "This bundle contains tailored Docker Compose stacks for each of your homelab nodes.\n"
            "The .env files contain generated secrets - keep them private.\n\n"
            "## Deploying to a Node:\n"
            "1. Copy the node folder to the node's deploy directory "
            "(e.g. `scp -r <folder>/. user@192.168.1.101:/opt/homelab/`)\n"
            "2. SSH into the node: `ssh user@<node_ip>`\n"
            "3. Run: `docker compose pull && docker compose up -d`\n"
        ))
    return Response(
        content=zip_buffer.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": "attachment; filename=homelab-stacks.zip"},
    )

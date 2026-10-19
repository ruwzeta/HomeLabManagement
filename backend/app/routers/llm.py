import uuid
from typing import List
from urllib.parse import urlparse

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse

from app.context import build_render_context
from app.database import delete_external_endpoint, list_external_endpoints, save_external_endpoint
from app.models import ExternalLLMEndpointCreate, LLMEndpoint, LLMModel, ModelPullRequest
from app.services import llm

router = APIRouter(prefix="/api/llm", tags=["Local LLMs"])


async def _all_endpoints() -> List[LLMEndpoint]:
    return llm.list_endpoints(await build_render_context()) + await list_external_endpoints()


async def _endpoint(service_id: str) -> LLMEndpoint:
    for ep in await _all_endpoints():
        if ep.service_id == service_id:
            return ep
    raise HTTPException(status_code=404, detail=f"No deployed LLM service '{service_id}'")


@router.get("/endpoints", response_model=List[LLMEndpoint])
async def get_endpoints():
    """LLM servers (Ollama, llama.cpp, vLLM...) placed on a node, plus registered external ones."""
    return await _all_endpoints()


@router.post("/external", response_model=LLMEndpoint)
async def register_external_endpoint(payload: ExternalLLMEndpointCreate):
    """Registers an LLM server HomeOrch did not deploy, e.g. a native llama-server on Windows."""
    base_url = payload.base_url.rstrip("/")
    endpoint = LLMEndpoint(
        service_id=f"ext-{uuid.uuid4().hex[:8]}",
        service_name=payload.name,
        api_kind=payload.api_kind,
        node_name=urlparse(base_url).hostname or base_url,
        base_url=base_url,
        external=True,
    )
    return await save_external_endpoint(endpoint)


@router.delete("/external/{service_id}")
async def remove_external_endpoint(service_id: str):
    if not await delete_external_endpoint(service_id):
        raise HTTPException(status_code=404, detail="External endpoint not found")
    return {"message": f"Removed {service_id}"}


@router.get("/{service_id}/models", response_model=List[LLMModel])
async def get_models(service_id: str):
    return await llm.list_models(await _endpoint(service_id))


@router.get("/{service_id}/running")
async def get_running(service_id: str):
    return await llm.running_models(await _endpoint(service_id))


@router.post("/{service_id}/models/pull")
async def pull_model(service_id: str, payload: ModelPullRequest):
    endpoint = await _endpoint(service_id)
    if endpoint.api_kind not in ("ollama", "llamacpp"):
        raise HTTPException(status_code=400, detail="Pulling models is only supported for Ollama and llama.cpp.")
    return StreamingResponse(llm.pull_model(endpoint, payload.name), media_type="text/plain")


@router.post("/{service_id}/models/load")
async def load_model(service_id: str, payload: ModelPullRequest):
    """llama.cpp router: start a model instance (it may evict another past --models-max)."""
    await llm.set_model_loaded(await _endpoint(service_id), payload.name, True)
    return {"message": f"Loading {payload.name}"}


@router.post("/{service_id}/models/unload")
async def unload_model(service_id: str, payload: ModelPullRequest):
    await llm.set_model_loaded(await _endpoint(service_id), payload.name, False)
    return {"message": f"Unloaded {payload.name}"}


@router.delete("/{service_id}/models/{name:path}")
async def delete_model(service_id: str, name: str):
    await llm.delete_model(await _endpoint(service_id), name)
    return {"message": f"Deleted {name}"}

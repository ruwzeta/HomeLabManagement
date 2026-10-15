from typing import List

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse

from app.context import build_render_context
from app.models import LLMEndpoint, LLMModel, ModelPullRequest
from app.services import llm

router = APIRouter(prefix="/api/llm", tags=["Local LLMs"])


async def _endpoint(service_id: str) -> LLMEndpoint:
    endpoints = llm.list_endpoints(await build_render_context())
    for ep in endpoints:
        if ep.service_id == service_id:
            return ep
    raise HTTPException(status_code=404, detail=f"No deployed LLM service '{service_id}'")


@router.get("/endpoints", response_model=List[LLMEndpoint])
async def get_endpoints():
    """LLM servers (Ollama, vLLM...) that are enabled and placed on a node."""
    return llm.list_endpoints(await build_render_context())


@router.get("/{service_id}/models", response_model=List[LLMModel])
async def get_models(service_id: str):
    return await llm.list_models(await _endpoint(service_id))


@router.get("/{service_id}/running")
async def get_running(service_id: str):
    return await llm.running_models(await _endpoint(service_id))


@router.post("/{service_id}/models/pull")
async def pull_model(service_id: str, payload: ModelPullRequest):
    endpoint = await _endpoint(service_id)
    if endpoint.api_kind != "ollama":
        raise HTTPException(status_code=400, detail="Pulling models is only supported for Ollama.")
    return StreamingResponse(llm.pull_model(endpoint, payload.name), media_type="text/plain")


@router.delete("/{service_id}/models/{name:path}")
async def delete_model(service_id: str, name: str):
    await llm.delete_model(await _endpoint(service_id), name)
    return {"message": f"Deleted {name}"}

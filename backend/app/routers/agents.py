import asyncio
from typing import List

from fastapi import APIRouter
from fastapi.responses import StreamingResponse

from app.context import build_render_context
from app.database import list_external_endpoints
from app.models import AgentChatRequest, AgentDashboardLogin, AgentInfo, AgentModelRequest, AgentStatus
from app.services import agents, llm
from app.services.streaming import iterate_blocking

router = APIRouter(prefix="/api/agents", tags=["AI agents"])


@router.get("", response_model=List[AgentInfo])
async def list_agents():
    """Hermes Agent and the Pi coding agent: where each is placed and its URLs."""
    return agents.list_agents(await build_render_context())


@router.get("/{service_id}/status", response_model=AgentStatus)
async def agent_status(service_id: str):
    info, node = agents.placed_agent(await build_render_context(), service_id)
    status = await asyncio.to_thread(agents.read_status, node, service_id)
    if info.kind == "hermes":
        status = await agents.hermes_health(info, status)
    return status


@router.put("/{service_id}/model")
async def set_agent_model(service_id: str, payload: AgentModelRequest):
    """Points the agent at one of HomeOrch's LLM endpoints (Ollama, llama.cpp, vLLM or a registered one)."""
    ctx = await build_render_context()
    _, node = agents.placed_agent(ctx, service_id)
    endpoints = llm.list_endpoints(ctx) + await list_external_endpoints()
    endpoint = next((e for e in endpoints if e.service_id == payload.endpoint_id), None)
    if endpoint is None:
        raise agents.AgentError(f"No LLM endpoint '{payload.endpoint_id}'", 404)
    base_url = agents.openai_base_url(ctx, endpoint, node)
    message = await asyncio.to_thread(agents.set_model, node, service_id, base_url, payload.model)
    return {"message": message, "base_url": base_url}


@router.post("/{service_id}/chat")
async def chat(service_id: str, payload: AgentChatRequest):
    """Sends one message and streams the agent's reply as NDJSON records."""
    ctx = await build_render_context()
    info, node = agents.placed_agent(ctx, service_id)
    if info.kind == "hermes":
        if not info.api_url:
            raise agents.AgentError("Hermes' API port is not published.", 409)
        key = ctx.secrets.get(agents.HERMES_API_KEY_SECRET, "")
        stream = agents.hermes_chat(info.api_url, key, payload.session_id, payload.message)
    else:
        stream = iterate_blocking(
            lambda stop: agents.pi_chat(node, service_id, payload.session_id, payload.message, stop)
        )
    return StreamingResponse(stream, media_type="application/x-ndjson")


@router.get("/{service_id}/dashboard-login", response_model=AgentDashboardLogin)
async def dashboard_login(service_id: str):
    """Hermes' web dashboard sign-in (basic auth with a password HomeOrch generated)."""
    ctx = await build_render_context()
    info, _ = agents.placed_agent(ctx, service_id)
    if info.kind != "hermes":
        raise agents.AgentError("Only Hermes has a web dashboard.", 404)
    return AgentDashboardLogin(
        url=info.dashboard_url,
        username=agents.HERMES_DASHBOARD_USER,
        password=ctx.secrets.get(agents.HERMES_DASHBOARD_SECRET, ""),
    )

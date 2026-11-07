import asyncio
from typing import List

from fastapi import APIRouter
from fastapi.responses import StreamingResponse

from app.context import build_render_context
from app.database import get_or_create_secrets, list_external_endpoints, save_allocation, secret_exists, set_secret
from app.models import AgentChatGPTModelRequest, AgentChatRequest, AgentCloudModelRequest, AgentDashboardLogin, AgentInfo, AgentModelRequest, AgentStatus
from app.services import agents, docker_ops, llm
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
    status.cloud_keys = [
        p for p in agents.CLOUD_PROVIDERS if await secret_exists(agents.cloud_secret_name(service_id, p))
    ]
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


@router.put("/{service_id}/cloud-model")
async def set_agent_cloud_model(service_id: str, payload: AgentCloudModelRequest):
    """Uses a cloud provider's model with an API key. HomeOrch stores the key as a secret, which
    reaches the container as the provider's environment variable when the node is redeployed."""
    ctx = await build_render_context()
    info, node = agents.placed_agent(ctx, service_id)
    spec = agents.CLOUD_PROVIDERS[payload.provider]
    secret = agents.cloud_secret_name(service_id, payload.provider)
    if payload.api_key:
        await set_secret(secret, payload.api_key)
    elif not await secret_exists(secret):
        raise agents.AgentError(f"Paste your {spec['label']} API key; HomeOrch doesn't have one yet.")
    key = payload.api_key or (await get_or_create_secrets([secret]))[secret]

    alloc = ctx.active_allocations[service_id]
    value = agents.cloud_env_value(service_id, payload.provider)
    if alloc.env_overrides.get(spec["env"]) != value:
        alloc.env_overrides[spec["env"]] = value
        await save_allocation(alloc)

    in_container = await asyncio.to_thread(
        agents.set_cloud_model, node, service_id, payload.provider, payload.model, key
    )
    redeploy = not in_container
    if redeploy:
        message = f"{info.name} will use {spec['label']} {payload.model} once {node.name} is redeployed."
    else:
        if info.kind == "hermes":
            await asyncio.to_thread(docker_ops.container_action, node, service_id, "restart")
        message = f"{info.name} now uses {spec['label']} {payload.model}."
    return {"message": message, "redeploy_node_id": node.id if redeploy else None, "node_name": node.name}


def _hermes_only(info, what: str) -> None:
    if info.kind != "hermes":
        raise agents.AgentError(f"{what} is only available for Hermes.", 404)


@router.post("/{service_id}/chatgpt-login")
async def chatgpt_login(service_id: str):
    """Starts Hermes' ChatGPT sign-in and streams what it prints (a URL and a code to enter there)
    as NDJSON records until the sign-in is approved or fails."""
    info, node = agents.placed_agent(await build_render_context(), service_id)
    _hermes_only(info, "ChatGPT sign-in")
    stream = iterate_blocking(lambda stop: agents.chatgpt_login(node, service_id, stop))
    return StreamingResponse(stream, media_type="application/x-ndjson")


@router.put("/{service_id}/chatgpt-model")
async def set_chatgpt_model(service_id: str, payload: AgentChatGPTModelRequest):
    """Uses a model through the ChatGPT account Hermes is signed in to."""
    info, node = agents.placed_agent(await build_render_context(), service_id)
    _hermes_only(info, "ChatGPT sign-in")
    message = await asyncio.to_thread(agents.set_chatgpt_model, node, service_id, payload.model)
    return {"message": message}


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

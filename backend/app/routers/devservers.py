from typing import Optional

from fastapi import APIRouter, Query
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from app.services import host_agent

router = APIRouter(prefix="/api/devservers", tags=["Dev servers"])


class DevServerProfile(BaseModel):
    name: str = Field(min_length=1)
    cwd: str = Field(min_length=1, description="Project folder on the host, e.g. C:\\Users\\me\\Code\\app")
    command: str = Field(min_length=1, description="e.g. npm run dev")
    port: Optional[int] = Field(default=None, ge=1, le=65535)
    env: dict[str, str] = Field(default_factory=dict)


@router.get("")
async def list_dev_servers(all: bool = Query(default=False, description="Include non-dev listeners")):
    """Dev servers listening on the host, plus the agent's status (never errors if it is offline)."""
    agent = await host_agent.status()
    if not agent["reachable"]:
        return {"agent": agent, "servers": [], "profiles": []}
    try:
        servers = await host_agent.request("GET", "/servers", params={"all": int(all)})
        profiles = await host_agent.request("GET", "/profiles")
    except host_agent.HostAgentError as exc:
        return {"agent": {**agent, "reachable": False, "error": exc.detail}, "servers": [], "profiles": []}
    return {"agent": agent, "servers": servers["servers"], "profiles": profiles}


@router.post("/servers/{pid}/{action}")
async def server_action(pid: int, action: str):
    if action not in ("stop", "restart"):
        raise host_agent.HostAgentError(f"Unknown action '{action}'", 400)
    return await host_agent.request("POST", f"/servers/{pid}/{action}", timeout=30.0)


@router.get("/servers/{pid}/logs", response_class=PlainTextResponse)
async def server_logs(pid: int, tail: int = Query(default=300, ge=1, le=5000)):
    return await host_agent.request("GET", f"/servers/{pid}/logs", params={"tail": tail}, text=True)


@router.get("/profiles")
async def list_profiles():
    return await host_agent.request("GET", "/profiles")


@router.post("/profiles")
async def create_profile(payload: DevServerProfile):
    return await host_agent.request("POST", "/profiles", json=payload.model_dump())


@router.put("/profiles/{profile_id}")
async def update_profile(profile_id: str, payload: DevServerProfile):
    return await host_agent.request("PUT", f"/profiles/{profile_id}", json=payload.model_dump())


@router.delete("/profiles/{profile_id}")
async def delete_profile(profile_id: str):
    return await host_agent.request("DELETE", f"/profiles/{profile_id}")


@router.post("/profiles/{profile_id}/{action}")
async def profile_action(profile_id: str, action: str):
    if action not in ("start", "stop"):
        raise host_agent.HostAgentError(f"Unknown action '{action}'", 400)
    return await host_agent.request("POST", f"/profiles/{profile_id}/{action}", timeout=30.0)


@router.get("/profiles/{profile_id}/logs", response_class=PlainTextResponse)
async def profile_logs(profile_id: str, tail: int = Query(default=300, ge=1, le=5000)):
    return await host_agent.request("GET", f"/profiles/{profile_id}/logs", params={"tail": tail}, text=True)

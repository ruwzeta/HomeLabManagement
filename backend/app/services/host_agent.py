"""Client for the HomeOrch host agent (host-agent/agent.py) running natively on the host."""

from typing import Any, Optional

import httpx

from app.config import settings

# Tests swap this for an httpx.MockTransport.
transport: Optional[httpx.AsyncBaseTransport] = None


class HostAgentError(Exception):
    def __init__(self, detail: str, status_code: int = 502):
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


def _client(timeout: float) -> httpx.AsyncClient:
    headers = {"Authorization": f"Bearer {settings.host_agent_token}"} if settings.host_agent_token else {}
    return httpx.AsyncClient(base_url=settings.host_agent_url, headers=headers, timeout=timeout,
                             transport=transport)


async def request(method: str, path: str, *, json: Any = None, params: Optional[dict] = None,
                  timeout: float = 20.0, text: bool = False) -> Any:
    try:
        async with _client(timeout) as client:
            res = await client.request(method, path, json=json, params=params)
    except httpx.HTTPError as exc:
        raise HostAgentError(
            f"Can't reach the host agent at {settings.host_agent_url} ({type(exc).__name__}). "
            "Start it with start-homeorch.ps1 on the host machine."
        )
    if res.status_code >= 400:
        try:
            detail = res.json().get("detail") or res.text
        except ValueError:
            detail = res.text or res.reason_phrase
        if res.status_code == 401:
            detail = "The host agent rejected HomeOrch's token - make sure both use the same HOMEORCH_API_TOKEN."
        # Pass client errors (404/409/400/403) through; anything else is a gateway problem.
        raise HostAgentError(detail, res.status_code if res.status_code < 500 else 502)
    return res.text if text else res.json()


async def status() -> dict:
    """Health check that never raises: used to show setup help in the UI."""
    try:
        info = await request("GET", "/health", timeout=4.0)
        return {"reachable": True, "url": settings.host_agent_url, "error": None, **info}
    except HostAgentError as exc:
        return {"reachable": False, "url": settings.host_agent_url, "error": exc.detail}

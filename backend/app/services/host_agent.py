"""Client for the HomeOrch host agent (host-agent/agent.py) running natively on the host."""

import time
from typing import Any, List, Optional, Tuple

import httpx

from app.config import settings
from app.models import GpuMetrics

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


# ---------------------------------------------------------------------------
# GPU readings
# ---------------------------------------------------------------------------

# HomeOrch's container has no GPU of its own, so on the machine it runs on nvidia-smi only
# works natively. After a failure the agent is left alone for a while: metrics are read often.
GPU_RETRY_SECONDS = 60.0
_gpu_failed: Optional[Tuple[float, str]] = None  # (monotonic time, reason)


def forget_gpu_failure() -> None:
    global _gpu_failed
    _gpu_failed = None


def keep_awake() -> None:
    """Restarts the host's countdown to sleep. Best effort: an older agent or a non-Windows host ignores it."""
    headers = {"Authorization": f"Bearer {settings.host_agent_token}"} if settings.host_agent_token else {}
    try:
        with httpx.Client(base_url=settings.host_agent_url, headers=headers, transport=transport, timeout=3.0) as client:
            client.post("/awake")
    except httpx.HTTPError:
        pass


def read_gpus(timeout: float = 6.0) -> Tuple[List[GpuMetrics], Optional[str]]:
    """The host's NVIDIA GPUs and, when there are none to report, why. Blocking; never raises."""
    global _gpu_failed
    if _gpu_failed and time.monotonic() - _gpu_failed[0] < GPU_RETRY_SECONDS:
        return [], _gpu_failed[1]
    headers = {"Authorization": f"Bearer {settings.host_agent_token}"} if settings.host_agent_token else {}
    try:
        with httpx.Client(base_url=settings.host_agent_url, headers=headers, transport=transport,
                          timeout=httpx.Timeout(timeout, connect=3.0)) as client:
            res = client.get("/gpu")
        if res.status_code == 404:
            error = "The host agent is an older version. Run start-homeorch.ps1 on the PC to update it."
        elif res.status_code == 401:
            error = "The host agent rejected HomeOrch's token. Make sure both use the same HOMEORCH_API_TOKEN."
        elif res.status_code >= 400:
            error = f"The host agent answered {res.status_code}."
        else:
            data = res.json()
            gpus = [GpuMetrics(**g) for g in data.get("gpus") or []]
            if gpus:
                _gpu_failed = None
                return gpus, None
            error = data.get("error") or "The host agent found no NVIDIA GPU."
    except httpx.HTTPError as exc:
        error = (f"Can't reach the host agent at {settings.host_agent_url} ({type(exc).__name__}). "
                 "Start it with start-homeorch.ps1 on the host machine.")
    except (ValueError, AttributeError, TypeError) as exc:
        error = f"The host agent sent an unreadable GPU report ({type(exc).__name__})."
    _gpu_failed = (time.monotonic(), error)
    return [], error

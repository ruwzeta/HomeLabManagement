"""
Management of local LLM servers deployed through HomeOrch.

Ollama endpoints support listing, pulling, unloading and deleting models; llama.cpp router-mode
servers also load and unload models; OpenAI-compatible servers (vLLM etc.)
support listing the served models.
"""
import json
from typing import AsyncIterator, List

import httpx

from app.models import LLMEndpoint, LLMModel
from app.services.compose_gen import RenderContext, host_port_for

HTTP_TIMEOUT = httpx.Timeout(10.0, read=30.0)
# A llama.cpp download that sends no event for this long is reported as stalled.
DOWNLOAD_IDLE_TIMEOUT = 120.0


class LLMError(Exception):
    pass


def _error_text(res: httpx.Response) -> str:
    """llama.cpp answers {"error": {"message": ...}}; fall back to the raw body."""
    try:
        err = res.json().get("error")
        return err.get("message", str(err)) if isinstance(err, dict) else str(err or res.text)
    except (ValueError, AttributeError):
        return res.text


def _same_model(a: str, b: str) -> bool:
    # The router may add the default quant tag to a repo given without one.
    a, b = a.lower(), b.lower()
    return a == b or ":" not in b and a.split(":")[0] == b


async def _llamacpp_call(endpoint: LLMEndpoint, method: str, path: str, **kwargs) -> httpx.Response:
    if endpoint.api_kind != "llamacpp":
        raise LLMError("This action is only supported for llama.cpp endpoints.")
    try:
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
            res = await client.request(method, f"{endpoint.base_url}{path}", **kwargs)
    except httpx.HTTPError as e:
        raise LLMError(f"Could not reach {endpoint.service_name} at {endpoint.base_url}: {e}") from e
    if res.status_code >= 400:
        raise LLMError(f"{endpoint.service_name}: {res.status_code} {_error_text(res)}")
    return res


def list_endpoints(ctx: RenderContext) -> List[LLMEndpoint]:
    endpoints = []
    node_map = ctx.node_map
    for service_id, alloc in ctx.active_allocations.items():
        svc = ctx.catalog[service_id]
        if not svc.api_kind:
            continue
        node = node_map[alloc.node_id]  # type: ignore[index]
        port = host_port_for(svc, alloc)
        endpoints.append(LLMEndpoint(
            service_id=service_id,
            service_name=svc.name,
            api_kind=svc.api_kind,
            node_id=node.id,
            node_name=node.name,
            base_url=f"http://{node.hostname}:{port}",
        ))
    return endpoints


async def list_models(endpoint: LLMEndpoint) -> List[LLMModel]:
    if endpoint.api_kind == "llamacpp":
        res = await _llamacpp_call(endpoint, "GET", "/models")
        return [
            LLMModel(
                name=m.get("id", ""),
                quantization=m["id"].rpartition(":")[2] if ":" in m.get("id", "") else None,
                status=(m.get("status") or {}).get("value"),
            )
            for m in res.json().get("data", [])
        ]
    try:
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
            if endpoint.api_kind == "ollama":
                res = await client.get(f"{endpoint.base_url}/api/tags")
                res.raise_for_status()
                models = []
                for m in res.json().get("models", []):
                    details = m.get("details") or {}
                    models.append(LLMModel(
                        name=m.get("name") or m.get("model", ""),
                        size_bytes=m.get("size"),
                        modified_at=m.get("modified_at"),
                        family=details.get("family"),
                        parameter_size=details.get("parameter_size"),
                        quantization=details.get("quantization_level"),
                    ))
                return models
            res = await client.get(f"{endpoint.base_url}/v1/models")
            res.raise_for_status()
            return [LLMModel(name=m.get("id", "")) for m in res.json().get("data", [])]
    except httpx.HTTPError as e:
        raise LLMError(f"Could not reach {endpoint.service_name} at {endpoint.base_url}: {e}") from e


async def running_models(endpoint: LLMEndpoint) -> List[dict]:
    if endpoint.api_kind != "ollama":
        return []
    try:
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
            res = await client.get(f"{endpoint.base_url}/api/ps")
            res.raise_for_status()
            return res.json().get("models", [])
    except httpx.HTTPError as e:
        raise LLMError(f"Could not reach {endpoint.service_name}: {e}") from e


async def set_model_loaded(endpoint: LLMEndpoint, name: str, loaded: bool) -> None:
    if endpoint.api_kind == "ollama":
        try:
            async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
                # An empty request only (un)loads the model: keep_alive 0 drops it straight away.
                res = await client.post(f"{endpoint.base_url}/api/generate",
                                        json={"model": name, **({} if loaded else {"keep_alive": 0})})
        except httpx.HTTPError as e:
            raise LLMError(f"Could not reach {endpoint.service_name} at {endpoint.base_url}: {e}") from e
        if res.status_code >= 400:
            raise LLMError(f"{endpoint.service_name}: {res.status_code} {_error_text(res)}")
        return
    await _llamacpp_call(endpoint, "POST", "/models/load" if loaded else "/models/unload", json={"model": name})


async def _pull_llamacpp(endpoint: LLMEndpoint, name: str) -> AsyncIterator[str]:
    """POST /models starts a background download; its progress arrives on GET /models/sse."""
    yield f"[INFO] Downloading '{name}' from Hugging Face on {endpoint.node_name}...\n"
    last_line = ""
    try:
        timeout = httpx.Timeout(10.0, read=DOWNLOAD_IDLE_TIMEOUT)
        async with httpx.AsyncClient(timeout=timeout) as client:
            # Subscribe before starting the download so no event is missed.
            async with client.stream("GET", f"{endpoint.base_url}/models/sse") as events:
                if events.status_code >= 400:
                    yield f"[ERROR] {events.status_code}: this llama-server has no router download API (update the image).\n"
                    return
                listed = (await client.get(f"{endpoint.base_url}/models")).json().get("data", [])
                if any(_same_model(m.get("id", ""), name) and (m.get("status") or {}).get("value")
                       not in ("downloading", "incomplete") for m in listed):
                    # A finished download emits no events, so waiting would only time out.
                    yield f"[SUCCESS] Model '{name}' is already downloaded.\n"
                    return
                res = await client.post(f"{endpoint.base_url}/models", json={"model": name})
                if res.status_code >= 400:
                    yield f"[ERROR] {res.status_code}: {_error_text(res)}\n"
                    return
                sse_event = ""
                async for raw in events.aiter_lines():
                    if raw.startswith("event:"):
                        sse_event = raw[6:].strip()
                        continue
                    if not raw.startswith("data:"):
                        continue
                    try:
                        event = json.loads(raw[5:])
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(event, dict) or not _same_model(str(event.get("model", "")), name):
                        continue
                    kind = event.get("event") or sse_event
                    if kind == "download_failed":
                        yield f"[ERROR] Download failed: {json.dumps(event.get('data') or {})}\n"
                        return
                    if kind == "download_finished":
                        break
                    if kind == "download_progress":
                        files = [f for f in (event.get("data") or {}).values() if isinstance(f, dict)]
                        done = sum(f.get("done") or 0 for f in files)
                        total = sum(f.get("total") or 0 for f in files)
                        line = f"downloading {100 * done / total:.0f}% of {total / 1024 ** 3:.2f} GB" if total else "downloading"
                        if line != last_line:
                            last_line = line
                            yield line + "\n"
                else:
                    yield "[ERROR] The server closed the event stream before the download finished; check the model list.\n"
                    return
    except httpx.ReadTimeout:
        yield f"[ERROR] No progress for {DOWNLOAD_IDLE_TIMEOUT:.0f}s; the download may still be running - refresh the model list.\n"
        return
    except httpx.HTTPError as e:
        yield f"[ERROR] Connection to {endpoint.base_url} failed: {e}\n"
        return
    yield f"[SUCCESS] Model '{name}' is downloaded. Load it, or send a request naming it.\n"


async def pull_model(endpoint: LLMEndpoint, name: str) -> AsyncIterator[str]:
    if endpoint.api_kind == "llamacpp":
        async for line in _pull_llamacpp(endpoint, name):
            yield line
        return
    if endpoint.api_kind != "ollama":
        raise LLMError("Pulling models is only supported for Ollama and llama.cpp endpoints.")
    yield f"[INFO] Pulling '{name}' on {endpoint.node_name}...\n"
    last_line = ""
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(10.0, read=None)) as client:
            async with client.stream(
                "POST", f"{endpoint.base_url}/api/pull", json={"model": name, "name": name, "stream": True}
            ) as res:
                if res.status_code >= 400:
                    body = (await res.aread()).decode(errors="replace")
                    yield f"[ERROR] {res.status_code}: {body}\n"
                    return
                async for raw in res.aiter_lines():
                    if not raw.strip():
                        continue
                    try:
                        event = json.loads(raw)
                    except json.JSONDecodeError:
                        continue
                    if event.get("error"):
                        yield f"[ERROR] {event['error']}\n"
                        return
                    line = event.get("status", "")
                    if event.get("total"):
                        pct = 100 * (event.get("completed") or 0) / event["total"]
                        line = f"{line} {pct:.0f}%"
                    if line and line != last_line:
                        last_line = line
                        yield line + "\n"
    except httpx.HTTPError as e:
        yield f"[ERROR] Connection to {endpoint.base_url} failed: {e}\n"
        return
    yield f"[SUCCESS] Model '{name}' is ready.\n"


async def delete_model(endpoint: LLMEndpoint, name: str) -> None:
    if endpoint.api_kind == "llamacpp":
        # Removes a cached (downloaded) model; files you put in the models folder stay.
        await _llamacpp_call(endpoint, "DELETE", "/models", params={"model": name})
        return
    if endpoint.api_kind != "ollama":
        raise LLMError("Deleting models is only supported for Ollama and llama.cpp endpoints.")
    try:
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
            res = await client.request("DELETE", f"{endpoint.base_url}/api/delete", json={"model": name, "name": name})
            if res.status_code == 404:
                raise LLMError(f"Model '{name}' not found.")
            res.raise_for_status()
    except httpx.HTTPError as e:
        raise LLMError(f"Delete failed: {e}") from e

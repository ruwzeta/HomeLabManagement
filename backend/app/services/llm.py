"""
Management of local LLM servers deployed through HomeOrch.

Ollama endpoints support listing, pulling and deleting models; OpenAI-compatible
servers (vLLM etc.) support listing the served models.
"""
import json
from typing import AsyncIterator, List

import httpx

from app.models import LLMEndpoint, LLMModel
from app.services.compose_gen import RenderContext, host_port_for

HTTP_TIMEOUT = httpx.Timeout(10.0, read=30.0)


class LLMError(Exception):
    pass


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


async def pull_model(endpoint: LLMEndpoint, name: str) -> AsyncIterator[str]:
    if endpoint.api_kind != "ollama":
        raise LLMError("Pulling models is only supported for Ollama endpoints.")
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
    if endpoint.api_kind != "ollama":
        raise LLMError("Deleting models is only supported for Ollama endpoints.")
    try:
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
            res = await client.request("DELETE", f"{endpoint.base_url}/api/delete", json={"model": name, "name": name})
            if res.status_code == 404:
                raise LLMError(f"Model '{name}' not found.")
            res.raise_for_status()
    except httpx.HTTPError as e:
        raise LLMError(f"Delete failed: {e}") from e

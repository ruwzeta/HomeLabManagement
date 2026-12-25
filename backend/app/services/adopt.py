"""
Adopting containers HomeOrch didn't start.

``unmanaged`` lists running containers on every node that aren't part of HomeOrch's stack, with
the catalog service each one looks like. ``adopt`` records one as an allocation with
``managed=False``: HomeOrch then shows and checks it in Service Hub, counts its ports in the
planner and links other services to it, but never deploys or removes it. A container that
matches no catalog service becomes a custom service built from ``docker inspect``.
"""
import asyncio
import json
import re
import shlex
from typing import Any, Dict, List, Tuple

from app import database as db
from app.context import build_render_context
from app.models import AdoptRequest, Node, PortMapping, ServiceAllocation, ServiceTemplate, UnmanagedContainer, VolumeMapping
from app.services import docker_ops, executor as ex
from app.services.connectors import ConnectorError, forget_key
from app.services.docker_ops import DockerError
from app.services.planner import ObservedContainer, compose_project_for, match_service

LIST_TIMEOUT = 15
# Containers HomeOrch runs for itself.
_OWN_IMAGES = ("restic/restic",)
_OWN_NAMES = re.compile(r"^homeorch([-_].*)?$")
# Variables every image sets; not worth copying into a template.
_NOISE_ENV = {"PATH", "HOSTNAME", "HOME", "TERM", "LANG", "LC_ALL"}


def _eligible(nodes: List[Node]) -> List[Node]:
    # Plain Windows nodes are reached for files only and run no containers HomeOrch can see.
    return [n for n in nodes if n.os_type != "windows"]


def _known_names(allocs: Dict[str, ServiceAllocation], node: Node) -> set:
    return {(a.service_id if a.managed else a.container_name) for a in allocs.values() if a.node_id == node.id}


async def unmanaged() -> Tuple[List[UnmanagedContainer], List[str]]:
    """(containers, nodes that couldn't be listed)."""
    ctx = await build_render_context()
    allocs = ctx.active_allocations
    nodes = _eligible(ctx.nodes)

    async def listing(node: Node):
        try:
            return await asyncio.wait_for(
                asyncio.to_thread(docker_ops.list_containers, node, False), LIST_TIMEOUT), None
        except (asyncio.TimeoutError, ex.ExecutorError, DockerError) as exc:
            return None, f"{node.name} ({str(exc)[:120] or 'timed out'})"

    found: List[UnmanagedContainer] = []
    failed: List[str] = []
    for node, (containers, error) in zip(nodes, await asyncio.gather(*(listing(n) for n in nodes))):
        if containers is None:
            failed.append(error)
            continue
        project = compose_project_for(node)
        known = _known_names(allocs, node)
        for c in containers:
            if (c.job_id or c.name in known or (c.compose_project and c.compose_project == project)
                    or _OWN_NAMES.match(c.name) or c.image.startswith(_OWN_IMAGES)):
                continue
            item = UnmanagedContainer(node_id=node.id, node_name=node.name, name=c.name, image=c.image, state=c.state,
                                      ports=c.ports, compose_project=c.compose_project)
            sid = match_service(ObservedContainer(name=c.name, image=c.image, compose_project=c.compose_project,
                                                  compose_service=c.compose_service), ctx.catalog)
            if sid:
                item.match_id, item.match_name = sid, ctx.catalog[sid].name
                if sid in allocs:
                    where = ctx.node_map[allocs[sid].node_id].name  # type: ignore[index]
                    item.match_taken = f"{ctx.catalog[sid].name} is already placed on {where}"
            found.append(item)
    return found, failed


# ---------------------------------------------------------------------------
# docker inspect
# ---------------------------------------------------------------------------

def inspect(node: Node, name: str) -> Dict[str, Any]:
    docker_ops.validate_container_ref(name)
    with ex.get_executor(node) as executor:
        res = executor.run(f"docker inspect --type container {shlex.quote(name)}", timeout=30)
        if not res.ok:
            raise ConnectorError(f"No container named {name} on {node.name}.", 404)
        try:
            info = json.loads(res.stdout)[0]
        except (ValueError, IndexError, KeyError):
            raise ConnectorError(f"docker inspect gave an unreadable answer for {name}.")
        image = (info.get("Config") or {}).get("Image") or ""
        img = executor.run(f"docker image inspect --format '{{{{json .Config.Env}}}}' {shlex.quote(image)}", timeout=30)
    try:
        info["_image_env"] = json.loads(img.stdout) if img.ok else []
    except ValueError:
        info["_image_env"] = []
    return info


def ports_of(info: Dict[str, Any]) -> List[PortMapping]:
    out: List[PortMapping] = []
    seen = set()
    for spec, bindings in ((info.get("HostConfig") or {}).get("PortBindings") or {}).items():
        cport, _, proto = spec.partition("/")
        for b in bindings or []:
            host = (b or {}).get("HostPort")
            if not (host and host.isdigit() and cport.isdigit()):
                continue
            key = (int(host), int(cport), proto or "tcp")
            if key not in seen:  # IPv4 and IPv6 bindings repeat each other
                seen.add(key)
                out.append(PortMapping(host=key[0], container=key[1], protocol=key[2]))
    return sorted(out, key=lambda p: (p.protocol != "tcp", p.container))


def mounts_of(info: Dict[str, Any]) -> List[VolumeMapping]:
    out = []
    for m in info.get("Mounts") or []:
        source = m.get("Source") if m.get("Type") == "bind" else m.get("Name") if m.get("Type") == "volume" else None
        if source and m.get("Destination"):
            out.append(VolumeMapping(host_path=source, container_path=m["Destination"], mode="rw" if m.get("RW", True) else "ro"))
    return out


def env_of(info: Dict[str, Any]) -> Dict[str, str]:
    image_env = set(info.get("_image_env") or [])
    out = {}
    for item in (info.get("Config") or {}).get("Env") or []:
        if item in image_env or "=" not in item:
            continue
        key, value = item.split("=", 1)
        if key not in _NOISE_ENV:
            out[key] = value
    return out


def slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9_-]+", "-", name.lower()).strip("-_")
    return (s or "service")[:63]


# ---------------------------------------------------------------------------
# Adopt and release
# ---------------------------------------------------------------------------

async def adopt(req: AdoptRequest) -> Tuple[str, str]:
    """Returns (service id, message)."""
    ctx = await build_render_context()
    node = ctx.node_map.get(req.node_id)
    if not node:
        raise ConnectorError("Unknown node.", 404)
    info = await asyncio.to_thread(inspect, node, req.container)
    ports, mounts = ports_of(info), mounts_of(info)

    if req.service_id:
        svc = ctx.catalog.get(req.service_id)
        if not svc:
            raise ConnectorError(f"Unknown service '{req.service_id}'.", 404)
        if req.service_id in ctx.active_allocations:
            where = ctx.node_map[ctx.active_allocations[req.service_id].node_id].name  # type: ignore[index]
            raise ConnectorError(f"{svc.name} is already placed on {where}. Disable it in the planner first, "
                                 "or adopt this container as a custom service.", 409)
        port_overrides = {}
        for p in svc.default_ports:
            real = next((r for r in ports if r.container == p.container and r.protocol == p.protocol), None)
            if real:
                port_overrides[p.container] = real.host
        volume_overrides = {}
        for v in svc.storage_requirements:
            real_mount = next((m for m in mounts if m.container_path.rstrip("/") == v.container_path.rstrip("/")), None)
            if real_mount:
                volume_overrides[v.container_path] = real_mount.host_path
        service_id, name = svc.id, svc.name
    else:
        service_id = req.new_id or slug(req.container)
        if service_id in ctx.catalog:
            raise ConnectorError(f"The catalog already has a service called '{service_id}'. Pick another id.", 409)
        config = info.get("Config") or {}
        template = ServiceTemplate(
            id=service_id, name=req.container, category="custom",
            description=f"Adopted from the container {req.container} on {node.name}. HomeOrch checks it but doesn't deploy it.",
            image=config.get("Image") or "unknown", default_ports=ports, storage_requirements=mounts,
            env_variables=env_of(info), min_ram_mb=256, min_cpu_cores=0.25, builtin=False,
        )
        await db.save_custom_service(template)
        port_overrides, volume_overrides, name = {}, {}, req.container

    await db.save_allocation(ServiceAllocation(
        service_id=service_id, node_id=node.id, enabled=True, managed=False, container_name=req.container,
        port_overrides=port_overrides, volume_overrides=volume_overrides))
    forget_key(service_id)
    return service_id, f"Adopted {req.container} on {node.name} as {name}. HomeOrch will check it but never redeploy it."


async def release(service_id: str) -> str:
    allocs = {a.service_id: a for a in await db.get_all_allocations()}
    alloc = allocs.get(service_id)
    if not alloc or alloc.managed:
        raise ConnectorError(f"'{service_id}' isn't an adopted container.", 400)
    await db.save_allocation(ServiceAllocation(service_id=service_id, node_id=None, enabled=False))
    forget_key(service_id)
    return (f"HomeOrch no longer follows {alloc.container_name}. The container keeps running; "
            "its catalog entry stays until you delete it.")


"""
Docker Compose generation.

Template values may contain placeholders that are resolved per node:

  {{service:<id>:host}}            address of another service, as seen from this node
  {{service:<id>:port[:<cport>]}}  its port (first port, or the one for container port <cport>)
  {{service:<id>:url}}             http://host:port
  {{node:host}}                    this node's hostname / IP
  {{self:port:<cport>}}            this service's published host port for <cport>
  {{secret:<name>}}                a random secret generated once and stored by HomeOrch

Services on the same node talk over the shared compose network (container name +
container port); services on other nodes are reached via node IP + host port.
Secrets are written to the node's .env file and referenced from the compose
file with ${...} interpolation so they never appear in the YAML itself.
"""
import re
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

import yaml

from app.models import Node, ServiceAllocation, ServiceTemplate

PLACEHOLDER_RE = re.compile(r"\{\{\s*(service|node|self|secret):([^}]*?)\s*\}\}")


@dataclass
class RenderContext:
    nodes: List[Node]
    allocations: List[ServiceAllocation]
    catalog: Dict[str, ServiceTemplate]
    secrets: Dict[str, str] = field(default_factory=dict)

    @property
    def node_map(self) -> Dict[str, Node]:
        return {n.id: n for n in self.nodes}

    @property
    def active_allocations(self) -> Dict[str, ServiceAllocation]:
        nodes = self.node_map
        return {
            a.service_id: a for a in self.allocations
            if a.enabled and a.node_id in nodes and a.service_id in self.catalog
        }


def secret_env_name(name: str) -> str:
    return "SECRET_" + re.sub(r"[^A-Za-z0-9]", "_", name).upper()


def _template_strings(svc: ServiceTemplate, alloc: Optional[ServiceAllocation]) -> Iterable[str]:
    yield from svc.env_variables.values()
    yield from (svc.command or [])
    if alloc:
        yield from alloc.env_overrides.values()


def collect_secret_names(catalog: Dict[str, ServiceTemplate], allocations: List[ServiceAllocation]) -> Set[str]:
    allocs = {a.service_id: a for a in allocations}
    names: Set[str] = set()
    for svc in catalog.values():
        for value in _template_strings(svc, allocs.get(svc.id)):
            for kind, arg in PLACEHOLDER_RE.findall(value):
                if kind == "secret" and arg:
                    names.add(arg.strip())
    return names


def host_port_for(svc: ServiceTemplate, alloc: Optional[ServiceAllocation], container_port: Optional[int] = None) -> Optional[int]:
    ports = svc.default_ports
    if not ports:
        return container_port
    mapping = next((p for p in ports if p.container == container_port), ports[0]) if container_port else ports[0]
    overrides = alloc.port_overrides if alloc else {}
    return overrides.get(mapping.container, mapping.host)


def routed_via(ctx: RenderContext, svc: ServiceTemplate, node_id: Optional[str]) -> Optional[str]:
    """The gateway whose network `svc` shares, if that gateway runs on the same node."""
    gateway = ctx.active_allocations.get(svc.network_via or "")
    return svc.network_via if gateway and gateway.node_id == node_id else None


def resolve_service_endpoint(
    ctx: RenderContext, target_id: str, from_node: Optional[Node], container_port: Optional[int] = None,
) -> Tuple[str, Optional[int], bool]:
    """Returns (host, port, resolved). Unresolved targets fall back to localhost."""
    svc = ctx.catalog.get(target_id)
    alloc = ctx.active_allocations.get(target_id)
    if not svc:
        return "localhost", container_port, False
    if not alloc:
        return "localhost", host_port_for(svc, None, container_port), False

    target_node = ctx.node_map[alloc.node_id]  # type: ignore[index]
    # An adopted container isn't on HomeOrch's network, so even neighbours use its published port.
    if from_node is not None and target_node.id == from_node.id and alloc.managed:
        cport = container_port or (svc.default_ports[0].container if svc.default_ports else None)
        return routed_via(ctx, svc, target_node.id) or target_id, cport, True
    return target_node.hostname, host_port_for(svc, alloc, container_port), True


def render_value(
    value: str,
    ctx: RenderContext,
    node: Node,
    svc: ServiceTemplate,
    alloc: Optional[ServiceAllocation],
    warnings: List[str],
    secret_refs: bool = True,
) -> str:
    def replace(match: "re.Match[str]") -> str:
        kind, arg = match.group(1), match.group(2).strip()
        parts = arg.split(":")
        if kind == "secret":
            if arg not in ctx.secrets:
                warnings.append(f"{svc.name}: secret '{arg}' has not been generated yet.")
                return ""
            return f"${{{secret_env_name(arg)}}}" if secret_refs else ctx.secrets[arg]
        if kind == "node":
            return node.hostname
        if kind == "self":
            cport = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else None
            port = host_port_for(svc, alloc, cport)
            return str(port) if port is not None else ""
        # kind == "service"
        target_id = parts[0]
        attr = parts[1] if len(parts) > 1 else "url"
        cport = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else None
        host, port, resolved = resolve_service_endpoint(ctx, target_id, node, cport)
        if not resolved:
            warnings.append(f"{svc.name} links to '{target_id}', which is not deployed on any node.")
        if attr == "host":
            return host
        if attr == "port":
            return str(port or "")
        return f"http://{host}:{port}" if port else f"http://{host}"

    if secret_refs:
        # Compose interpolates "$"; escape literal dollars so only our refs expand.
        parts = PLACEHOLDER_RE.split(value)
        # re.split with 2 groups yields [text, kind, arg, text, kind, arg, ..., text]
        rebuilt = []
        for i in range(0, len(parts), 3):
            rebuilt.append(parts[i].replace("$", "$$"))
            if i + 2 < len(parts):
                rebuilt.append("{{" + parts[i + 1] + ":" + parts[i + 2] + "}}")
        value = "".join(rebuilt)
    return PLACEHOLDER_RE.sub(replace, value)


def gpu_settings(svc: ServiceTemplate, node: Node) -> Dict[str, Any]:
    """Compose keys that expose the node's GPU to the service, if appropriate."""
    wants_gpu = svc.requires_gpu or svc.preferred_gpu_type != "none"
    if not wants_gpu or not node.has_gpu or node.gpu_vendor == "none":
        return {}
    pref = svc.preferred_gpu_type
    if node.gpu_vendor == "nvidia" and (pref in ("any", "nvidia") or svc.requires_gpu):
        count: Any = "all" if svc.gpu_count < 0 else max(svc.gpu_count, 1)
        return {
            "deploy": {
                "resources": {
                    "reservations": {
                        "devices": [{"driver": "nvidia", "count": count, "capabilities": ["gpu"]}]
                    }
                }
            }
        }
    if node.gpu_vendor == "intel" and pref in ("any", "intel_quicksync"):
        return {"devices": ["/dev/dri:/dev/dri"]}
    if node.gpu_vendor == "amd" and pref in ("any", "amd"):
        return {"devices": ["/dev/dri:/dev/dri", "/dev/kfd:/dev/kfd"]}
    return {}


def generate_node_compose(node: Node, ctx: RenderContext) -> Tuple[str, str, List[str]]:
    """Returns (docker-compose.yml, .env, warnings) for the node."""
    warnings: List[str] = []
    # Adopted containers run on their own; HomeOrch only knows where they are.
    node_allocations = [a for a in ctx.active_allocations.values() if a.node_id == node.id and a.managed]

    compose: Dict[str, Any] = {
        "services": {},
        "networks": {"homelab-network": {"driver": "bridge"}},
    }

    for alloc in node_allocations:
        svc = ctx.catalog[alloc.service_id]
        gpu = gpu_settings(svc, node)
        image = svc.gpu_images.get(node.gpu_vendor, svc.image) if gpu else svc.image
        service_def: Dict[str, Any] = {
            "image": image,
            "container_name": alloc.service_id,
            "restart": "unless-stopped",
            "logging": {"driver": "json-file", "options": {"max-size": "10m", "max-file": "3"}},
            "networks": ["homelab-network"],
        }
        # Build only the default image; a GPU-specific image is pulled instead.
        if svc.build and image == svc.image:
            # Compose interpolates $VAR in these, so escape them for the Dockerfile.
            service_def["build"] = {
                "context": svc.build.context.replace("$", "$$"),
                "dockerfile_inline": svc.build.dockerfile_inline.replace("$", "$$"),
            }
        if svc.init:
            service_def["init"] = True

        if svc.command:
            service_def["command"] = [render_value(c, ctx, node, svc, alloc, warnings) for c in svc.command]

        ports = []
        for p in svc.default_ports:
            host_port = alloc.port_overrides.get(p.container, p.host)
            suffix = f"/{p.protocol}" if p.protocol != "tcp" else ""
            ports.append(f"{host_port}:{p.container}{suffix}")
        if ports:
            service_def["ports"] = ports

        volumes = []
        for v in svc.storage_requirements:
            host_path = alloc.volume_overrides.get(v.container_path, v.host_path)
            if node.os_type == "windows_wsl" and host_path.startswith("/media/"):
                # WSL typically reaches Windows drives via /mnt/<drive>/
                host_path = f"/mnt/c/homelab_media/{host_path.split('/')[-1]}"
            volumes.append(f"{host_path}:{v.container_path}:{v.mode}")
        if volumes:
            service_def["volumes"] = volumes

        env = dict(svc.env_variables)
        env.update(alloc.env_overrides)
        if env:
            service_def["environment"] = [
                f"{k}={render_value(v, ctx, node, svc, alloc, warnings)}" for k, v in env.items()
            ]

        if svc.shm_size:
            service_def["shm_size"] = svc.shm_size
        if svc.ipc:
            service_def["ipc"] = svc.ipc

        if svc.cap_add:
            service_def["cap_add"] = list(svc.cap_add)

        service_def.update(gpu)
        if svc.requires_gpu and "deploy" not in service_def and "devices" not in service_def:
            warnings.append(f"{svc.name} requires a GPU but {node.name} has no compatible GPU configured.")
        if svc.devices:
            service_def["devices"] = service_def.get("devices", []) + list(svc.devices)

        via = routed_via(ctx, svc, node.id)
        if via:
            # Shares the gateway's network stack; its ports are published on the gateway below.
            del service_def["networks"]
            service_def["network_mode"] = f"service:{via}"
            service_def["depends_on"] = [via]
        elif svc.network_via:
            via_name = ctx.catalog[svc.network_via].name if svc.network_via in ctx.catalog else svc.network_via
            warnings.append(
                f"{svc.name} is not routed through {via_name}: deploy {via_name} on {node.name} to send its traffic over the VPN."
            )

        compose["services"][alloc.service_id] = service_def

    for service_id, service_def in compose["services"].items():
        if "network_mode" in service_def and "ports" in service_def:
            gateway = compose["services"][service_def["network_mode"].split(":", 1)[1]]
            gateway["ports"] = gateway.get("ports", []) + service_def.pop("ports")

    used_secrets = collect_secret_names(
        {a.service_id: ctx.catalog[a.service_id] for a in node_allocations}, node_allocations
    )

    env_lines = [
        f"# HomeOrch environment for node: {node.name}",
        f"# Generated for {node.os_type} ({node.hostname}). Contains secrets - keep private.",
        "",
        "PUID=1000",
        "PGID=1000",
        "TZ=Etc/UTC",
        f"NODE_IP={node.hostname}",
        "",
    ]
    for name in sorted(used_secrets):
        if name in ctx.secrets:
            env_lines.append(f"{secret_env_name(name)}={ctx.secrets[name]}")

    header = (
        "# ====================================================================\n"
        "# HomeOrch Auto-Generated Docker Stack\n"
        f"# Node: {node.name} ({node.hostname})\n"
        f"# Operating System: {node.os_type}\n"
        f"# GPU: {node.gpu_info if node.has_gpu else 'None'}\n"
        f"# Active Services: {', '.join(compose['services'].keys()) or 'None'}\n"
        "# ====================================================================\n\n"
    )
    yaml_str = header + yaml.dump(compose, sort_keys=False, indent=2)
    # De-duplicate warnings while preserving order.
    unique_warnings = list(dict.fromkeys(warnings))
    return yaml_str, "\n".join(env_lines) + "\n", unique_warnings

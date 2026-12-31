"""
Turning a docker-compose file into custom catalog templates.

Each Compose service becomes a ServiceTemplate draft the user reviews before saving. Supported:
image, ports (short and long form), volumes (bind mounts, named volumes kept as folders under
the deploy dir), environment (list or map; ``${VAR:-default}`` takes the default), command,
cap_add, devices, shm_size, ipc, init, depends_on, ``network_mode: service:x``, NVIDIA GPUs
(``deploy.resources.reservations.devices`` or ``runtime: nvidia``) and memory limits. What
can't be carried over (build, env_file, port ranges, unset variables) comes back as warnings.
"""
import asyncio
import ipaddress
import re
import shlex
import socket
from typing import Any, Dict, List, Optional, Set, Tuple
from urllib.parse import urlsplit

import httpx
import yaml

from app.models import ComposeImportResult, PortMapping, ServiceTemplate, VolumeMapping

# Tests swap this for an httpx.MockTransport.
transport: Optional[httpx.AsyncBaseTransport] = None

MAX_BYTES = 512_000
_VAR = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?:(:?[-?])([^}]*))?\}|\$([A-Za-z_][A-Za-z0-9_]*)")
_GITHUB_BLOB = re.compile(r"^https://github\.com/([^/]+)/([^/]+)/blob/(.+)$")


class ComposeImportError(Exception):
    def __init__(self, detail: str, status_code: int = 400):
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


# ---------------------------------------------------------------------------
# Fetching from a URL
# ---------------------------------------------------------------------------

def _public_host(host: str) -> bool:
    try:
        infos = socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)
    except OSError:
        return False
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if not ip.is_global:
            return False
    return True


async def fetch(url: str) -> str:
    """Downloads a compose file from a public https URL (GitHub blob links are read raw)."""
    url = url.strip()
    if m := _GITHUB_BLOB.match(url):
        url = f"https://raw.githubusercontent.com/{m.group(1)}/{m.group(2)}/{m.group(3)}"
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        raise ComposeImportError("Give an https link to the compose file, or paste it.")
    # Only public addresses: this runs inside the home network.
    if transport is None and not await asyncio.to_thread(_public_host, parts.hostname):
        raise ComposeImportError(f"{parts.hostname} isn't a public address. Paste the file instead.")
    try:
        async with httpx.AsyncClient(timeout=15.0, transport=transport, follow_redirects=False) as client:
            async with client.stream("GET", url) as res:
                if res.status_code != 200:
                    raise ComposeImportError(f"{parts.hostname} answered {res.status_code}.")
                body = b""
                async for chunk in res.aiter_bytes():
                    body += chunk
                    if len(body) > MAX_BYTES:
                        raise ComposeImportError("That file is bigger than 500 KB.")
    except httpx.HTTPError as exc:
        raise ComposeImportError(f"Can't download it ({type(exc).__name__}).", 502)
    return body.decode("utf-8", errors="replace")


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------

def _slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9_-]+", "-", str(name).lower()).strip("-_")
    return (s or "service")[:63]


def _title(name: str) -> str:
    return " ".join(w.capitalize() for w in re.split(r"[-_ ]+", str(name)) if w) or str(name)


def _interpolate(value: Any, unset: Set[str]) -> str:
    def replace(m: "re.Match[str]") -> str:
        name = m.group(1) or m.group(4)
        op, default = m.group(2), m.group(3)
        if op and "-" in op and default is not None:
            return default
        unset.add(name)
        return ""
    escaped = "\x00"
    return _VAR.sub(replace, str(value).replace("$$", escaped)).replace(escaped, "$")


def _ports(raw: Any, name: str, warnings: List[str], unset: Set[str]) -> List[PortMapping]:
    out: List[PortMapping] = []
    for p in raw or []:
        if isinstance(p, dict):
            target, published = p.get("target"), p.get("published")
            proto = str(p.get("protocol") or "tcp")
            if target is None:
                continue
            host = _interpolate(published, unset) if published is not None else str(target)
            spec = (host, str(target), proto)
        else:
            text = _interpolate(p, unset)
            text, _, proto = text.partition("/")
            pieces = text.split(":")
            if len(pieces) == 1:
                spec = (pieces[0], pieces[0], proto or "tcp")
            else:
                spec = (pieces[-2], pieces[-1], proto or "tcp")  # an IP in front is dropped
        host, container, proto = spec
        if "-" in host or "-" in container:
            warnings.append(f"{name}: port range {host}:{container} skipped. Add the ports one by one.")
            continue
        if not (host.isdigit() and container.isdigit()):
            warnings.append(f"{name}: couldn't read the port '{p}'.")
            continue
        out.append(PortMapping(host=int(host), container=int(container), protocol=proto if proto in ("tcp", "udp") else "tcp"))
    return out


def _volumes(raw: Any, name: str, sid: str, named: Set[str], warnings: List[str], unset: Set[str]) -> List[VolumeMapping]:
    out: List[VolumeMapping] = []
    for v in raw or []:
        if isinstance(v, dict):
            kind = v.get("type", "volume")
            source, target = v.get("source"), v.get("target")
            mode = "ro" if v.get("read_only") else "rw"
            if kind == "tmpfs" or not target:
                continue
        else:
            parts = _interpolate(v, unset).split(":")
            if len(parts) == 1:
                continue  # an anonymous volume: nothing to keep
            source, target = parts[0], parts[1]
            mode = "ro" if len(parts) > 2 and "ro" in parts[2].split(",") else "rw"
            kind = "bind" if source.startswith(("/", ".", "~")) else "volume"
        source = _interpolate(source, unset) if source else ""
        if kind == "volume" or (source and not source.startswith(("/", ".", "~"))):
            if source not in named and source:
                warnings.append(f"{name}: the named volume '{source}' becomes the folder ./{sid}/{source}.")
                named.add(source)
            host = f"./{sid}/{source or 'data'}"
        elif source.startswith("~"):
            warnings.append(f"{name}: '{source}' starts with ~; check the path on the node.")
            host = source
        elif source.startswith("./") or source.startswith("/"):
            host = source
        elif source.startswith(".."):
            warnings.append(f"{name}: '{source}' points outside the stack's folder; check the path on the node.")
            host = source
        else:
            host = "./" + source.lstrip("./")
        out.append(VolumeMapping(host_path=host, container_path=str(target), mode=mode))
    return out


def _env(raw: Any, unset: Set[str]) -> Dict[str, str]:
    if isinstance(raw, dict):
        return {str(k): "" if v is None else _interpolate(v, unset) for k, v in raw.items()}
    out = {}
    for item in raw or []:
        key, _, value = str(item).partition("=")
        out[key] = _interpolate(value, unset)
    return out


def _memory_mb(value: Any) -> Optional[int]:
    m = re.match(r"^\s*(\d+(?:\.\d+)?)\s*([kmgt]?)i?b?\s*$", str(value or ""), re.IGNORECASE)
    if not m:
        return None
    scale = {"": 1 / 1048576, "k": 1 / 1024, "m": 1, "g": 1024, "t": 1048576}[m.group(2).lower()]
    return max(64, int(float(m.group(1)) * scale))


def _wants_nvidia(spec: Dict[str, Any]) -> bool:
    if spec.get("runtime") == "nvidia":
        return True
    devices = (((spec.get("deploy") or {}).get("resources") or {}).get("reservations") or {}).get("devices") or []
    for d in devices:
        caps = [str(c) for c in d.get("capabilities") or []]
        if d.get("driver") == "nvidia" or "gpu" in caps:
            return True
    return False


def parse(text: str) -> Tuple[List[ServiceTemplate], List[str]]:
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ComposeImportError(f"That isn't valid YAML: {str(exc).splitlines()[0]}")
    services = data.get("services") if isinstance(data, dict) else None
    if not isinstance(services, dict) or not services:
        raise ComposeImportError("No services: in that file.")
    ids = {key: _slug(key) for key in services}
    templates: List[ServiceTemplate] = []
    warnings: List[str] = []
    named: Set[str] = set()
    for key, spec in services.items():
        spec = spec or {}
        sid, name = ids[key], _title(key)
        unset: Set[str] = set()
        image = _interpolate(spec.get("image") or "", unset)
        if not image:
            what = "is built from source" if spec.get("build") else "has no image"
            warnings.append(f"{key}: skipped, it {what}. HomeOrch deploys published images.")
            continue
        if spec.get("build"):
            warnings.append(f"{key}: build: ignored, the image {image} is pulled instead.")
        if spec.get("env_file"):
            warnings.append(f"{key}: env_file isn't read. Add those variables to the service after saving.")
        command = spec.get("command")
        if isinstance(command, str):
            try:
                command = shlex.split(command)
            except ValueError:
                command = command.split()
        depends = spec.get("depends_on") or []
        depends = list(depends.keys()) if isinstance(depends, dict) else list(depends)
        network_via = None
        mode = str(spec.get("network_mode") or "")
        if mode.startswith("service:"):
            network_via = ids.get(mode[len("service:"):])
        elif mode:
            warnings.append(f"{key}: network_mode '{mode}' isn't carried over.")
        limits = ((spec.get("deploy") or {}).get("resources") or {}).get("limits") or {}
        memory = _memory_mb(spec.get("mem_limit") or limits.get("memory"))
        gpu = _wants_nvidia(spec)
        shm = spec.get("shm_size")
        template = ServiceTemplate(
            id=sid, name=name, category="custom",
            description=f"Imported from a docker-compose file ({key}).",
            image=image,
            default_ports=_ports(spec.get("ports"), key, warnings, unset),
            storage_requirements=_volumes(spec.get("volumes"), key, sid, named, warnings, unset),
            env_variables=_env(spec.get("environment"), unset),
            command=[str(c) for c in command] if isinstance(command, list) else None,
            init=bool(spec.get("init")),
            shm_size=str(shm) if shm else None,
            ipc=str(spec["ipc"]) if spec.get("ipc") else None,
            cap_add=[str(c) for c in spec.get("cap_add") or []],
            devices=[str(d) for d in spec.get("devices") or []],
            network_via=network_via,
            dependencies=[ids[d] for d in depends if d in ids],
            min_ram_mb=memory or 512,
            requires_gpu=gpu,
            preferred_gpu_type="nvidia" if gpu else "none",
            builtin=False,
        )
        if unset:
            warnings.append(f"{key}: no value for {', '.join(sorted(unset))}; set them on the service after saving.")
        templates.append(template)
    if not templates:
        raise ComposeImportError("None of the services in that file can be imported. " + " ".join(warnings))
    return templates, warnings


async def import_compose(text: str, url: str, existing: Set[str]) -> ComposeImportResult:
    if not text.strip() and url.strip():
        text = await fetch(url)
    if not text.strip():
        raise ComposeImportError("Paste a docker-compose file or give a link to one.")
    templates, warnings = parse(text)
    return ComposeImportResult(templates=templates, warnings=warnings,
                               conflicts=[t.id for t in templates if t.id in existing])

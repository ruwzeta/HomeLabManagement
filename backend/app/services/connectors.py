"""
Service connectors at work: Service Hub's health checks, card numbers, buttons and backup hints.

Every enabled, placed service gets a connector (its template's, or a plain HTTP check of its
first port). Home Assistant joins as an outside service once its URL and token are set.

- **Health**: every minute, one ``docker ps -a`` per node tells whether each container runs;
  running ones then get their HTTP or TCP check. Results are kept in memory, sampled into
  ``service_health`` for the uptime figure, and fed to Insights alerts (``alert_conditions``).
- **Credentials** come from the service's own config file on the node (cached 10 minutes), a
  key pasted once (``app_settings``), or the keys the Media and Home Assistant tabs already hold.
- **Widgets** and **actions** call the service's API with that credential, on demand.
"""
import asyncio
import base64
import logging
import posixpath
import re
import shlex
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import httpx

from app import database as db
from app.context import build_render_context
from app.models import (
    AlertSettings, BackupCoverage, BackupHint, ConnectorAction, CredentialSpec, HealthCheck, HomeAssistantConfig,
    MediaConfig, Node, ServiceAllocation, ServiceConnector, ServiceHealth, ServiceHubItem, ServiceHubView,
    ServiceTemplate, WidgetStat, WidgetValue,
)
from app.services import docker_ops, executor as ex
from app.services.compose_gen import RenderContext, host_port_for
from app.services.docker_ops import DockerError
from app.services.jobs import _host_path

logger = logging.getLogger(__name__)

# Tests swap this for an httpx.MockTransport.
transport: Optional[httpx.AsyncBaseTransport] = None

CHECK_SECONDS = 60
CHECK_TIMEOUT = 5.0
API_TIMEOUT = 10.0
LIST_TIMEOUT = 15
KEY_CACHE_SECONDS = 600
PARALLEL_CHECKS = 16
HA_ID = "home-assistant"
# Host folders that are never a service's own data.
_NOT_DATA = ("/var/run", "/run", "/dev", "/proc", "/sys", "/var/lib/docker", "/etc/localtime", "/etc/timezone")

HA_CONNECTOR = ServiceConnector(
    health=HealthCheck(path="/api/", ok_status=[200], with_credential=True),
    credential=CredentialSpec(kind="home_assistant", send_as="Authorization", template="Bearer {key}",
                              help="Uses the access token saved in the Home Assistant tab."),
    widgets=[
        WidgetStat(label="Entities", path="/api/states", field="#", format="count"),
        WidgetStat(label="Updates", path="/api/states", where={"entity_id": "update.*", "state": "on"}, format="count"),
        WidgetStat(label="Unavailable", path="/api/states", where={"state": "unavailable"}, format="count"),
    ],
    actions=[
        ConnectorAction(id="reload-automations", label="Reload automations", path="/api/services/automation/reload"),
    ],
)


class ConnectorError(Exception):
    def __init__(self, detail: str, status_code: int = 502):
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


@dataclass
class Target:
    id: str
    name: str
    category: str
    connector: ServiceConnector
    kind: str = "service"                       # service | external
    node: Optional[Node] = None
    container: Optional[str] = None
    adopted: bool = False
    svc: Optional[ServiceTemplate] = None
    alloc: Optional[ServiceAllocation] = None
    base_url: Optional[str] = None              # where HomeOrch reaches the checked port
    api_url: Optional[str] = None               # where widgets and actions go (the web port, else the checked one)
    web_url: Optional[str] = None
    health_port: Optional[int] = None           # host port of the check
    ha: Optional[HomeAssistantConfig] = None


# Health, by target id, and what alerts need to describe it after the target list changes.
_state: Dict[str, ServiceHealth] = {}
_since_ts: Dict[str, float] = {}
_meta: Dict[str, Tuple[str, str, str]] = {}     # id -> (name, node id, node name)
_keys: Dict[str, Tuple[float, str]] = {}        # id -> (time read, key) for config-file keys


def _now_iso(ts: Optional[float] = None) -> str:
    return datetime.fromtimestamp(ts or time.time(), timezone.utc).isoformat(timespec="seconds")


# ---------------------------------------------------------------------------
# Which services, and where
# ---------------------------------------------------------------------------

def connector_for(svc: ServiceTemplate) -> ServiceConnector:
    if svc.connector:
        return svc.connector
    if not any(p.protocol == "tcp" for p in svc.default_ports):
        return ServiceConnector(health=HealthCheck(kind="container"), has_web=False)
    return ServiceConnector()


def _tcp_ports(svc: ServiceTemplate) -> List[int]:
    return [p.container for p in svc.default_ports if p.protocol == "tcp"]


def _published(svc: ServiceTemplate, alloc: ServiceAllocation, cport: Optional[int]) -> Optional[int]:
    """The host port for a container port, or None when the service doesn't publish it."""
    if cport is None or not any(p.container == cport for p in svc.default_ports):
        return None
    return host_port_for(svc, alloc, cport)


def _service_target(ctx: RenderContext, svc: ServiceTemplate, alloc: ServiceAllocation) -> Target:
    node = ctx.node_map[alloc.node_id]  # type: ignore[index]
    connector = connector_for(svc)
    tcp = _tcp_ports(svc)
    check_cport = connector.health.port or (tcp[0] if tcp else None)
    hport = _published(svc, alloc, check_cport)
    t = Target(id=svc.id, name=svc.name, category=svc.category, connector=connector, node=node,
               container=alloc.container_name if not alloc.managed and alloc.container_name else svc.id,
               adopted=not alloc.managed, svc=svc, alloc=alloc, health_port=hport)
    if hport:
        t.base_url = f"http://{node.hostname}:{hport}"
    wport = _published(svc, alloc, connector.web_port or check_cport)
    if wport:
        t.api_url = f"http://{node.hostname}:{wport}"
        if connector.has_web:
            t.web_url = f"{t.api_url}{connector.web_path}"
    return t


async def _ha_config() -> Optional[HomeAssistantConfig]:
    raw = await db.get_setting("homeassistant")
    return HomeAssistantConfig.model_validate_json(raw) if raw else None


async def targets(ctx: Optional[RenderContext] = None) -> List[Target]:
    ctx = ctx or await build_render_context()
    found = [_service_target(ctx, ctx.catalog[sid], alloc) for sid, alloc in ctx.active_allocations.items()]
    ha = await _ha_config()
    if ha and ha.url:
        url = ha.url.rstrip("/")
        found.append(Target(id=HA_ID, name="Home Assistant", category="home", connector=HA_CONNECTOR,
                            kind="external", base_url=url, api_url=url, web_url=url, ha=ha))
    for t in found:
        _meta[t.id] = (t.name, t.node.id if t.node else "", t.node.name if t.node else "")
    return found


async def target(service_id: str) -> Target:
    for t in await targets():
        if t.id == service_id:
            return t
    raise ConnectorError(f"'{service_id}' isn't placed on a node, so Service Hub doesn't follow it.", 404)


def check_text(t: Target) -> str:
    h = t.connector.health
    if h.kind == "container" or t.kind == "service" and not t.base_url:
        return "Container running"
    if h.kind == "tcp":
        return f"TCP port {t.health_port}"
    where = f" on port {t.health_port}" if t.health_port else ""
    return f"HTTP {h.path}{where}"


# ---------------------------------------------------------------------------
# Credentials
# ---------------------------------------------------------------------------

def _volumes(svc: ServiceTemplate, alloc: Optional[ServiceAllocation]) -> List[Tuple[str, str, str]]:
    """(container path, host path, mode) after the allocation's overrides."""
    overrides = alloc.volume_overrides if alloc else {}
    return [(v.container_path, overrides.get(v.container_path, v.host_path), v.mode) for v in svc.storage_requirements]


def host_path_for(t: Target, container_path: str) -> Optional[str]:
    """The folder or file on the node behind a path in the container, or None when no bind mount holds it."""
    if not t.svc or not t.node:
        return None
    best: Optional[Tuple[str, str]] = None
    for cpath, hpath, _ in _volumes(t.svc, t.alloc):
        cpath = cpath.rstrip("/") or "/"
        inside = container_path == cpath or container_path.startswith(cpath.rstrip("/") + "/")
        if inside and (best is None or len(cpath) > len(best[0])) and ("/" in hpath):
            best = (cpath, hpath)
    if not best:
        return None
    rest = container_path[len(best[0]):].lstrip("/")
    base = _host_path(t.node, best[1]).rstrip("/") or "/"
    return posixpath.join(base, rest) if rest else base


def _read_config_key(t: Target, spec: CredentialSpec) -> str:
    path = host_path_for(t, spec.file)
    if not path:
        raise ConnectorError(f"{t.name} has no volume holding {spec.file}, so HomeOrch can't read its API key.", 400)
    with ex.get_executor(t.node) as executor:  # type: ignore[arg-type]
        res = executor.run(f"cat {shlex.quote(path)}", timeout=15)
    match = re.search(spec.pattern, res.stdout) if res.ok else None
    if not match:
        raise ConnectorError(f"No API key in {path} on {t.node.name}. Start {t.name} once so it writes its config.",  # type: ignore[union-attr]
                             400)
    return match.group(1)


def _paste_key(service_id: str) -> str:
    return f"connector_key:{service_id}"


async def credential(t: Target) -> Optional[str]:
    """The service's key, or None when it needs none. Raises when it needs one HomeOrch doesn't have."""
    spec = t.connector.credential
    if spec.kind == "none":
        return None
    if spec.kind == "home_assistant":
        if not t.ha or not t.ha.token:
            raise ConnectorError("Save a Home Assistant access token in the Home Assistant tab.", 400)
        return t.ha.token
    if spec.kind == "media":
        raw = await db.get_setting("media")
        key = getattr(MediaConfig.model_validate_json(raw), f"{spec.file}_api_key", None) if raw else None
        if not key:
            raise ConnectorError(f"Save the {t.name} API key in the Media tab first.", 400)
        return key
    if spec.kind == "paste":
        key = await db.get_setting(_paste_key(t.id))
        if not key:
            raise ConnectorError(f"Paste {t.name}'s key on its card first. {spec.help}".strip(), 400)
        return key
    cached = _keys.get(t.id)
    if cached and time.monotonic() - cached[0] < KEY_CACHE_SECONDS:
        return cached[1]
    key = await asyncio.to_thread(_read_config_key, t, spec)
    _keys[t.id] = (time.monotonic(), key)
    return key


async def has_credential(t: Target) -> str:
    """none | ok | missing, without reading files on nodes."""
    spec = t.connector.credential
    if spec.kind == "none":
        return "none"
    if spec.kind == "config_file":
        return "ok"  # read when first needed; a failure shows on the widgets
    try:
        await credential(t)
        return "ok"
    except ConnectorError:
        return "missing"


async def save_pasted_key(t: Target, value: str) -> None:
    if t.connector.credential.kind != "paste":
        raise ConnectorError(f"{t.name} doesn't take a pasted key.", 400)
    await db.save_setting(_paste_key(t.id), value.strip())


def auth(spec: CredentialSpec, key: Optional[str]) -> Tuple[Dict[str, str], Dict[str, str]]:
    """(headers, query parameters) that carry the key."""
    if not key:
        return {}, {}
    if spec.send_as == "basic":
        return {"Authorization": "Basic " + base64.b64encode(key.encode()).decode()}, {}
    if spec.send_as.startswith("query:"):
        return {}, {spec.send_as[len("query:"):]: key}
    return {spec.send_as: spec.template.replace("{key}", key)}, {}


def forget_key(service_id: str) -> None:
    _keys.pop(service_id, None)


# ---------------------------------------------------------------------------
# Health
# ---------------------------------------------------------------------------

def _container_states(node: Node) -> Dict[str, str]:
    return {c.name: c.state for c in docker_ops.list_containers(node, include_stopped=True)}


async def _node_states(nodes: List[Node]) -> Dict[str, Optional[Dict[str, str]]]:
    async def one(node: Node) -> Tuple[str, Optional[Dict[str, str]]]:
        try:
            return node.id, await asyncio.wait_for(asyncio.to_thread(_container_states, node), LIST_TIMEOUT)
        except (asyncio.TimeoutError, ex.ExecutorError, DockerError):
            return node.id, None
        except Exception:  # noqa: BLE001 - one bad node must not stop the others
            logger.exception("Listing containers on %s failed", node.name)
            return node.id, None
    return dict(await asyncio.gather(*(one(n) for n in nodes)))


def _client(base_url: str, timeout: float) -> httpx.AsyncClient:
    return httpx.AsyncClient(base_url=base_url, timeout=httpx.Timeout(timeout, connect=min(timeout, 4.0)),
                             transport=transport, follow_redirects=False)


async def _probe(t: Target) -> ServiceHealth:
    h = t.connector.health
    started = time.monotonic()

    def done(status: str, detail: str) -> ServiceHealth:
        return ServiceHealth(status=status, detail=detail, latency_ms=round((time.monotonic() - started) * 1000, 1))

    if h.kind == "tcp":
        host = t.node.hostname if t.node else ""
        try:
            _, writer = await asyncio.wait_for(asyncio.open_connection(host, t.health_port), CHECK_TIMEOUT)
            writer.close()
            return done("up", f"Port {t.health_port} answers")
        except (OSError, asyncio.TimeoutError) as exc:
            return done("down", f"Port {t.health_port} doesn't answer ({type(exc).__name__})")
    headers: Dict[str, str] = {}
    params: Dict[str, str] = {}
    if h.with_credential:
        try:
            headers, params = auth(t.connector.credential, await credential(t))
        except ConnectorError as exc:
            return ServiceHealth(status="unknown", detail=exc.detail)
    try:
        async with _client(t.base_url or "", CHECK_TIMEOUT) as client:
            res = await client.get(h.path, headers=headers, params=params)
    except httpx.HTTPError as exc:
        return done("down", f"No answer on {h.path} ({type(exc).__name__})")
    ok = res.status_code in h.ok_status if h.ok_status else res.status_code < 500
    return done("up" if ok else "down", f"HTTP {res.status_code} on {h.path}")


async def check(t: Target, states: Dict[str, Optional[Dict[str, str]]]) -> ServiceHealth:
    if t.kind == "service":
        assert t.node is not None
        on_node = states.get(t.node.id)
        if on_node is None:
            return ServiceHealth(status="unknown", detail=f"Can't list containers on {t.node.name}")
        state = on_node.get(t.container or "")
        if state is None:
            what = "was removed" if t.adopted else "isn't deployed yet"
            return ServiceHealth(status="missing", detail=f"The container {t.container} {what} on {t.node.name}")
        if state != "running":
            return ServiceHealth(status="stopped", detail=f"The container is {state}")
        if t.connector.health.kind == "container" or not t.base_url:
            return ServiceHealth(status="up", detail="The container is running")
    return await _probe(t)


async def check_all(now: Optional[float] = None) -> Dict[str, ServiceHealth]:
    ts = now or time.time()
    found = await targets()
    nodes = {t.node.id: t.node for t in found if t.node}
    states = await _node_states(list(nodes.values()))
    gate = asyncio.Semaphore(PARALLEL_CHECKS)

    async def one(t: Target) -> ServiceHealth:
        async with gate:
            try:
                return await check(t, states)
            except Exception as exc:  # noqa: BLE001
                logger.exception("Checking %s failed", t.name)
                return ServiceHealth(status="unknown", detail=f"Check failed: {type(exc).__name__}")

    results = await asyncio.gather(*(one(t) for t in found))
    samples = []
    current = set()
    for t, health in zip(found, results):
        current.add(t.id)
        previous = _state.get(t.id)
        health.checked_at = _now_iso(ts)
        if previous and previous.status == health.status:
            health.since = previous.since
        else:
            health.since = health.checked_at
            _since_ts[t.id] = ts
        _state[t.id] = health
        if health.status in ("up", "down", "stopped"):
            samples.append((t.id, health.status == "up", health.latency_ms))
    for gone in set(_state) - current:
        _state.pop(gone, None)
        _since_ts.pop(gone, None)
    if samples:
        await db.save_health_samples(int(ts), samples)
    return dict(_state)


def health_of(service_id: str) -> ServiceHealth:
    return _state.get(service_id) or ServiceHealth()


def alert_conditions(cfg: AlertSettings, now: float, open_keys: frozenset = frozenset()) -> Dict[str, Tuple[str, str, str, str]]:
    """Services whose check has failed for cfg.service_down_minutes: key -> (kind, node id, title, message)."""
    if not cfg.service_down:
        return {}
    found: Dict[str, Tuple[str, str, str, str]] = {}
    for sid, (name, node_id, node_name) in _meta.items():
        key = f"service:{sid}"
        health = _state.get(sid)
        if health is None:
            continue
        if health.status == "unknown" and key in open_keys:
            # Not checked since HomeOrch started, or the node can't be listed: keep an open alert open.
            found[key] = ("service", node_id, f"{name} is down", health.detail or "Not checked yet")
            continue
        if health.status not in ("down", "stopped"):
            continue
        minutes = (now - _since_ts.get(sid, now)) / 60
        if minutes >= cfg.service_down_minutes or key in open_keys:
            where = f" on {node_name}" if node_name else ""
            found[key] = ("service", node_id, f"{name} is down{where}",
                          f"{name}'s health check fails: {health.detail}. See Service Hub in HomeOrch.")
    return found


async def run_forever() -> None:
    await asyncio.sleep(20)  # let start-up finish first
    while True:
        started = time.monotonic()
        try:
            await check_all()
        except Exception:  # noqa: BLE001
            logger.exception("Service Hub checks failed")
        await asyncio.sleep(max(5.0, CHECK_SECONDS - (time.monotonic() - started)))


# ---------------------------------------------------------------------------
# Card numbers and buttons
# ---------------------------------------------------------------------------

def _matches(item: Any, where: Dict[str, str]) -> bool:
    if not isinstance(item, dict):
        return False
    for field, wanted in where.items():
        value = str(item.get(field, ""))
        if wanted.endswith("*") and not value.startswith(wanted[:-1]):
            return False
        if not wanted.endswith("*") and value != wanted:
            return False
    return True


def extract(data: Any, field: str, where: Optional[Dict[str, str]] = None) -> float:
    """The number at ``field`` in a JSON reply (see WidgetStat)."""
    count = field.endswith("#")
    path = field[:-1] if count else field
    value = data
    for part in [p for p in path.split(".") if p]:
        if isinstance(value, list) and part.isdigit() and int(part) < len(value):
            value = value[int(part)]
        elif isinstance(value, dict) and part in value:
            value = value[part]
        else:
            raise ValueError(f"no '{part}' in the reply")
    if where:
        if not isinstance(value, list):
            raise ValueError("the reply isn't a list")
        return float(sum(1 for item in value if _matches(item, where)))
    if count:
        if not isinstance(value, (list, dict)):
            raise ValueError("the reply isn't a list")
        return float(len(value))
    if isinstance(value, bool):
        return float(value)
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        return float(value)
    raise ValueError("not a number")


def format_value(value: float, fmt: str) -> str:
    if fmt == "percent":
        return f"{value:.0f}%"
    if fmt == "bytes":
        for unit in ("B", "KB", "MB", "GB", "TB"):
            if value < 1024 or unit == "TB":
                return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
            value /= 1024
    if fmt == "count" or value.is_integer():
        return f"{value:,.0f}"
    return f"{value:,.2f}"


async def _api(t: Target, method: str, path: str, body: Any = None, timeout: float = API_TIMEOUT) -> httpx.Response:
    if not t.api_url:
        raise ConnectorError(f"{t.name} publishes no port HomeOrch can reach.", 400)
    headers, params = auth(t.connector.credential, await credential(t))
    try:
        async with _client(t.api_url, timeout) as client:
            res = await client.request(method, path, headers=headers, params=params, json=body)
    except httpx.HTTPError as exc:
        raise ConnectorError(f"Can't reach {t.name} at {t.api_url} ({type(exc).__name__}).")
    if res.status_code in (401, 403):
        forget_key(t.id)  # it may have been regenerated; read it again next time
        # Never pass a 401 through: the dashboard would read it as HomeOrch's own login prompt.
        raise ConnectorError(f"{t.name} refused the key HomeOrch sent ({res.status_code}).")
    if res.status_code >= 400:
        raise ConnectorError(f"{t.name} answered {res.status_code}: {res.text.strip()[:200]}")
    return res


async def widgets(t: Target) -> List[WidgetValue]:
    stats = t.connector.widgets
    if not stats:
        return []
    replies: Dict[str, Any] = {}
    errors: Dict[str, str] = {}

    async def fetch(path: str) -> None:
        try:
            res = await _api(t, "GET", path)
            replies[path] = res.json()
        except ConnectorError as exc:
            errors[path] = exc.detail
        except ValueError:
            errors[path] = "The reply isn't JSON"

    await asyncio.gather(*(fetch(p) for p in dict.fromkeys(s.path for s in stats)))
    out = []
    for s in stats:
        if s.path in errors:
            out.append(WidgetValue(label=s.label, error=errors[s.path]))
            continue
        try:
            value = extract(replies[s.path], s.field, s.where)
            out.append(WidgetValue(label=s.label, value=value, text=format_value(value, s.format)))
        except ValueError as exc:
            out.append(WidgetValue(label=s.label, error=f"Can't read it: {exc}"))
    return out


async def run_action(t: Target, action_id: str) -> str:
    if action_id == "restart":
        if t.kind != "service" or not t.node or not t.container:
            raise ConnectorError(f"HomeOrch can't restart {t.name}.", 400)
        await asyncio.to_thread(docker_ops.container_action, t.node, t.container, "restart")
        return f"Restarted {t.name}."
    action = next((a for a in t.connector.actions if a.id == action_id), None)
    if not action:
        raise ConnectorError(f"{t.name} has no action '{action_id}'.", 404)
    res = await _api(t, action.method, action.path, action.body, timeout=30.0)
    return f"{action.label}: {t.name} accepted it (HTTP {res.status_code})."


# ---------------------------------------------------------------------------
# Backups
# ---------------------------------------------------------------------------

def _is_data(host_path: str) -> bool:
    if host_path.startswith("./"):
        return True
    return host_path.startswith("/") and not any(host_path == p or host_path.startswith(p + "/") for p in _NOT_DATA)


def backup_paths(t: Target) -> Optional[BackupCoverage]:
    """The folders and volumes to back up, or None when the service keeps nothing worth backing up."""
    if t.kind != "service" or not t.svc or not t.node:
        return None
    hint = t.connector.backup or BackupHint()
    if hint.paths is not None and not hint.paths:
        return None
    vols = _volumes(t.svc, t.alloc)
    wanted = hint.paths if hint.paths is not None else [c for c, h, mode in vols if mode == "rw" and (
        _is_data(h) or "/" not in h)]
    paths: List[str] = []
    volumes: List[str] = []
    for cpath in wanted:
        host = host_path_for(t, cpath)
        if host:
            paths.append(host)
            continue
        named = next((h for c, h, _ in vols if c.rstrip("/") == cpath.rstrip("/") and "/" not in h), None)
        if named:
            volumes.append(named)
    if not paths and not volumes:
        return None
    return BackupCoverage(paths=list(dict.fromkeys(paths)), volumes=list(dict.fromkeys(volumes)), stop=hint.stop)


def _under(path: str, folder: str) -> bool:
    folder = folder.rstrip("/") or "/"
    return path == folder or path.startswith(folder.rstrip("/") + "/")


def covering_jobs(t: Target, coverage: BackupCoverage, jobs: list) -> List[str]:
    names = []
    for job in jobs:
        if not t.node or job.node_id != t.node.id:
            continue
        folders = [_host_path(t.node, s.value) for s in job.sources if s.kind == "path"]
        vols = {s.value for s in job.sources if s.kind == "volume"}
        if all(any(_under(p, f) for f in folders) for p in coverage.paths) and set(coverage.volumes) <= vols:
            names.append(job.name)
    return names


# ---------------------------------------------------------------------------
# The page
# ---------------------------------------------------------------------------

async def hub_view(checks_enabled: bool = True) -> ServiceHubView:
    found = await targets()
    now = int(time.time())
    uptime = await db.health_uptime(now - 86400)
    usage = {(r["node_id"], r["name"]): r for r in await db.placement_container_stats(now - 3600)}
    jobs = await db.list_backups("backup_jobs")
    items: List[ServiceHubItem] = []
    for t in found:
        cred = await has_credential(t)
        item = ServiceHubItem(
            id=t.id, name=t.name, category=t.category, kind=t.kind,  # type: ignore[arg-type]
            node_id=t.node.id if t.node else None, node_name=t.node.name if t.node else "",
            container=t.container, adopted=t.adopted, web_url=t.web_url, check=check_text(t),
            health=health_of(t.id), uptime_24h=uptime.get(t.id),
            credential=cred, credential_kind=t.connector.credential.kind,  # type: ignore[arg-type]
            credential_help=t.connector.credential.help,
            widgets=[w.label for w in t.connector.widgets], actions=t.connector.actions,
            can_restart=t.kind == "service",
        )
        coverage = backup_paths(t)
        if coverage:
            coverage.covered_by = covering_jobs(t, coverage, jobs)
            item.backup = coverage
        if t.node and t.container and (row := usage.get((t.node.id, t.container))):
            item.cpu_percent = row.get("cpu_avg")
            item.mem_mb = row.get("mem_avg")
        items.append(item)
    order = {"down": 0, "stopped": 1, "missing": 2, "unknown": 3, "up": 4}
    items.sort(key=lambda i: (order.get(i.health.status, 5), i.name.lower()))
    counts: Dict[str, int] = {}
    for i in items:
        counts[i.health.status] = counts.get(i.health.status, 0) + 1
    return ServiceHubView(items=items, counts=counts, checks_enabled=checks_enabled)

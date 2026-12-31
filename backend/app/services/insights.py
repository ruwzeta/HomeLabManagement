"""
Insights: per-minute metric history for nodes and containers, and alerts.

Every minute each node is sampled over its usual executor (one SSH session: host metrics,
``docker stats`` and container restart counts). CPU % and network rates come from the
difference between two samples, so the first sample after start-up has none.

Retention: raw samples for 7 days, hourly averages for 90 days. Sampling runs inside
HomeOrch, so nothing is collected while HomeOrch is stopped.

Alerts (node offline, disk nearly full, container restart loop) are opened and closed as
conditions change, and posted to Home Assistant as persistent notifications.
"""
import asyncio
import logging
import re
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Tuple

from app import database as db
from app.models import (
    ActivityDay, ActivityStats, AlertEvent, AlertSettings, HomeAssistantConfig, ContainerMetricPoint, ContainerMetricSeries,
    HostMetrics, InsightsSummary, MetricRange, Node, NodeInsight, NodeMetricPoint, NodeMetricSeries,
)
from app.services import connectors
from app.services import datahealth
from app.services import docker_ops
from app.services import executor as ex
from app.services import homeassistant as ha
from app.services.update_service import notify

logger = logging.getLogger(__name__)

SAMPLE_SECONDS = 60
SAMPLE_TIMEOUT = 45
RAW_RETENTION = timedelta(days=7)
HOURLY_RETENTION = timedelta(days=90)
ALERT_RETENTION = timedelta(days=90)

# range -> (seconds covered, bucket seconds, read the hourly table)
RANGES: Dict[str, Tuple[int, int, bool]] = {
    "1h": (3600, 60, False),
    "24h": (86400, 300, False),
    "7d": (7 * 86400, 3600, True),
    "30d": (30 * 86400, 3 * 3600, True),
}

_SECTION = "@@HOMEORCH-CTR@@"
_CONTAINER_SCRIPT = (
    f"docker stats --no-stream --format '{{{{json .}}}}' 2>/dev/null; echo {_SECTION}; "
    "docker ps -q --filter status=running --filter status=restarting 2>/dev/null"
    " | xargs -r docker inspect --format '{{.Name}} {{.RestartCount}}' 2>/dev/null"
)

ALERTS_KEY = "alerts"


@dataclass
class NodeSample:
    metrics: HostMetrics
    containers: List[dict] = field(default_factory=list)  # name, cpu_percent, mem_mb, net_rx, net_tx, restart_count


# Previous counters, to turn totals into rates: node id -> (ts, cpu total, cpu idle, rx, tx)
_prev_node: Dict[str, Tuple[float, Optional[int], Optional[int], Optional[int], Optional[int]]] = {}
# (node id, container name) -> (ts, rx bytes, tx bytes)
_prev_ctr: Dict[Tuple[str, str], Tuple[float, Optional[float], Optional[float]]] = {}
# node id -> unix time it was first seen unreachable in the current outage
_down_since: Dict[str, float] = {}
_last_rollup_hour: Optional[int] = None
_last_prune: float = 0.0


# ---------------------------------------------------------------------------
# Sampling
# ---------------------------------------------------------------------------

def parse_container_section(out: str) -> List[dict]:
    stats_part, _, restarts_part = out.partition(_SECTION)
    rows: Dict[str, dict] = {}
    for s in docker_ops.parse_container_stats(stats_part):
        if not s.name:
            continue
        used, _ = docker_ops.split_io(s.mem_usage)
        rx, tx = docker_ops.split_io(s.net_io)
        rows[s.name] = {
            "name": s.name,
            "cpu_percent": s.cpu_percent,
            "mem_mb": round(used / 1024 / 1024, 1) if used is not None else None,
            "net_rx": rx,
            "net_tx": tx,
            "restart_count": None,
        }
    for line in restarts_part.splitlines():
        parts = line.strip().rsplit(" ", 1)
        if len(parts) != 2 or not parts[1].isdigit():
            continue
        name = parts[0].lstrip("/")
        rows.setdefault(name, {"name": name, "cpu_percent": None, "mem_mb": None, "net_rx": None, "net_tx": None})
        rows[name]["restart_count"] = int(parts[1])
    return list(rows.values())


def sample_node(node: Node) -> NodeSample:
    """Host metrics plus per-container stats and restart counts, in one session."""
    try:
        with ex.get_executor(node, timeout=5) as executor:
            result = executor.run(docker_ops._metrics_script(node), timeout=15)
            metrics = docker_ops.parse_metrics(node.id, result.stdout)
            if not result.ok and metrics.mem_total_mb is None:
                # Connected, but the command failed or timed out: no metrics is not "up".
                error = (result.stderr or result.stdout).strip()[:300] or f"exit code {result.exit_code}"
                return NodeSample(HostMetrics(node_id=node.id, reachable=False, error=error))
            containers: List[dict] = []
            try:
                containers = parse_container_section(executor.run(_CONTAINER_SCRIPT, timeout=30).stdout)
            except ex.ExecutorError as e:
                logger.info("Container stats failed on %s: %s", node.name, e)
            return NodeSample(docker_ops.fill_host_gpus(node, metrics), containers)
    except ex.ExecutorError as e:
        return NodeSample(HostMetrics(node_id=node.id, reachable=False, error=str(e)))


def _rate(now: float, prev_ts: float, cur: Optional[float], prev: Optional[float]) -> Optional[float]:
    if cur is None or prev is None or now <= prev_ts or cur < prev:
        return None  # first sample, or the counter reset (reboot, container recreated)
    return round((cur - prev) / (now - prev_ts), 1)


def node_row(sample: HostMetrics, ts: int) -> dict:
    row = {"node_id": sample.node_id, "ts": ts, "reachable": 1.0 if sample.reachable else 0.0}
    if not sample.reachable:
        _prev_node.pop(sample.node_id, None)
        return row

    cpu = None
    prev = _prev_node.get(sample.node_id)
    if prev and sample.cpu_ticks_total is not None and prev[1] is not None:
        total = sample.cpu_ticks_total - prev[1]
        idle = (sample.cpu_ticks_idle or 0) - (prev[2] or 0)
        if total > 0 and 0 <= idle <= total:
            cpu = round(100.0 * (total - idle) / total, 1)
    rx = _rate(ts, prev[0], sample.net_rx_bytes, prev[3]) if prev else None
    tx = _rate(ts, prev[0], sample.net_tx_bytes, prev[4]) if prev else None
    _prev_node[sample.node_id] = (ts, sample.cpu_ticks_total, sample.cpu_ticks_idle,
                                  sample.net_rx_bytes, sample.net_tx_bytes)

    gpus = sample.gpus
    utils = [g.utilization_percent for g in gpus if g.utilization_percent is not None]
    mems = [g.memory_used_mb for g in gpus if g.memory_used_mb is not None]
    temps = [g.temperature_c for g in gpus if g.temperature_c is not None]
    row.update(
        cpu_percent=cpu,
        load_1=sample.load_1,
        mem_used_mb=sample.mem_used_mb,
        mem_total_mb=sample.mem_total_mb,
        disk_used_gb=sample.disk_used_gb,
        disk_total_gb=sample.disk_total_gb,
        net_rx_bps=rx,
        net_tx_bps=tx,
        gpu_percent=round(sum(utils) / len(utils), 1) if utils else None,
        gpu_mem_used_mb=sum(mems) if mems else None,
        gpu_temp_c=max(temps) if temps else None,
        containers_running=sample.containers_running,
    )
    return row


def container_rows(node_id: str, containers: List[dict], ts: int) -> List[dict]:
    rows = []
    for c in containers:
        key = (node_id, c["name"])
        prev = _prev_ctr.get(key)
        rows.append({
            "node_id": node_id,
            "name": c["name"],
            "ts": ts,
            "cpu_percent": c.get("cpu_percent"),
            "mem_mb": c.get("mem_mb"),
            "net_rx_bps": _rate(ts, prev[0], c.get("net_rx"), prev[1]) if prev else None,
            "net_tx_bps": _rate(ts, prev[0], c.get("net_tx"), prev[2]) if prev else None,
            "restart_count": c.get("restart_count"),
        })
        _prev_ctr[key] = (ts, c.get("net_rx"), c.get("net_tx"))
    return rows


async def collect(now: Optional[float] = None) -> List[Tuple[Node, NodeSample]]:
    # Windows nodes are reached for files only: no Linux metrics, and no offline alerts.
    nodes = [n for n in await db.get_all_nodes() if n.os_type != "windows"]

    async def one(node: Node) -> NodeSample:
        try:
            return await asyncio.wait_for(asyncio.to_thread(sample_node, node), timeout=SAMPLE_TIMEOUT)
        except asyncio.TimeoutError:
            return NodeSample(HostMetrics(node_id=node.id, reachable=False, error="Timed out"))

    samples = await asyncio.gather(*(one(n) for n in nodes))
    ts = int(now or time.time())
    node_rows, ctr_rows = [], []
    for node, sample in zip(nodes, samples):
        node_rows.append(node_row(sample.metrics, ts))
        ctr_rows.extend(container_rows(node.id, sample.containers, ts))
    await db.save_samples(node_rows, ctr_rows)
    return list(zip(nodes, samples))


async def housekeeping(now: Optional[float] = None) -> None:
    """Rolls finished hours into the hourly tables and prunes old data."""
    global _last_rollup_hour, _last_prune
    now = now or time.time()
    hour = int(now) // 3600 * 3600
    if _last_rollup_hour != hour:
        # From the last hour already rolled up (re-done, as it may have been partial), so hours
        # left behind while HomeOrch was stopped are covered too.
        last = await db.last_rolled_hour()
        since = int(now - RAW_RETENTION.total_seconds()) if last is None else min(last, hour - 3600)
        await db.roll_up_hours(since, hour)
        _last_rollup_hour = hour
    if now - _last_prune >= 3600:
        await db.prune_samples(int(now - RAW_RETENTION.total_seconds()),
                               int(now - HOURLY_RETENTION.total_seconds()))
        await db.prune_alerts((datetime.now(timezone.utc) - ALERT_RETENTION).isoformat(timespec="seconds"))
        _last_prune = now


# ---------------------------------------------------------------------------
# Alerts
# ---------------------------------------------------------------------------

async def get_alert_settings() -> AlertSettings:
    raw = await db.get_setting(ALERTS_KEY)
    return AlertSettings.model_validate_json(raw) if raw else AlertSettings()


async def save_alert_settings(cfg: AlertSettings) -> AlertSettings:
    await db.save_setting(ALERTS_KEY, cfg.model_dump_json())
    return cfg


def _notification_id(key: str) -> str:
    return "homeorch_alert_" + re.sub(r"[^a-zA-Z0-9_]", "_", key)


async def _dismiss(key: str) -> None:
    raw = await db.get_setting("homeassistant")
    if not raw:
        return
    cfg = HomeAssistantConfig.model_validate_json(raw)
    if not cfg.url or not cfg.token:
        return
    try:
        await ha._request(cfg, "POST", "/api/services/persistent_notification/dismiss",
                          json={"notification_id": _notification_id(key)})
    except ha.HomeAssistantError as exc:
        logger.warning("Dismissing Home Assistant notification failed: %s", exc.detail)


async def conditions(results: List[Tuple[Node, NodeSample]], cfg: AlertSettings, now: float,
                     open_keys: frozenset = frozenset()) -> Dict[str, Tuple[str, str, str, str]]:
    """Alert conditions that hold right now: key -> (kind, node id, title, message)."""
    found: Dict[str, Tuple[str, str, str, str]] = {}
    for node, sample in results:
        m = sample.metrics
        if not m.reachable:
            since = _down_since.setdefault(node.id, now)
            minutes = (now - since) / 60
            key = f"offline:{node.id}"
            # An outage that was already alerted on stays open across a HomeOrch restart.
            if minutes >= cfg.offline_minutes or key in open_keys:
                found[key] = (
                    "offline", node.id, f"{node.name} is offline",
                    f"HomeOrch can't reach {node.name} ({node.hostname}). Last error: {m.error or 'unknown'}",
                )
            continue
        _down_since.pop(node.id, None)

        if m.disk_total_gb and m.disk_used_gb is not None:
            pct = 100.0 * m.disk_used_gb / m.disk_total_gb
            if pct >= cfg.disk_percent:
                found[f"disk:{node.id}"] = (
                    "disk", node.id, f"Disk {pct:.0f}% full on {node.name}",
                    f"{node.name} has used {m.disk_used_gb:.0f} of {m.disk_total_gb:.0f} GB on the disk holding "
                    f"{node.deploy_dir}.",
                )

        since = int(now - cfg.restart_window_minutes * 60)
        for c in sample.containers:
            if c.get("restart_count") is None:
                continue
            increase = await db.restart_increase(node.id, c["name"], since)
            if increase >= cfg.restart_count:
                found[f"restarts:{node.id}:{c['name']}"] = (
                    "restarts", node.id, f"{c['name']} keeps restarting on {node.name}",
                    f"The container {c['name']} on {node.name} restarted {increase} times in the last "
                    f"{cfg.restart_window_minutes} minutes. Check its logs in HomeOrch's Logs tab.",
                )
    # Data Health's conditions (stale sensors, disk forecasts, anomalies, overdue backups), as
    # found by its last evaluation.
    found.update(datahealth.alert_conditions())
    # Service Hub: services whose health check keeps failing.
    found.update(connectors.alert_conditions(cfg, now, frozenset(open_keys)))
    return found


async def evaluate_alerts(results: List[Tuple[Node, NodeSample]], now: Optional[float] = None) -> None:
    now = now or time.time()
    cfg = await get_alert_settings()
    open_events = {e.key: e for e in await db.open_alerts()}
    current = await conditions(results, cfg, now, set(open_events)) if cfg.enabled else {}

    for key, (kind, node_id, title, message) in current.items():
        event = open_events.get(key)
        if event:
            if event.message != message:
                event.message = message
                await db.save_alert(event)
            continue
        event = AlertEvent(id=uuid.uuid4().hex, key=key, kind=kind, node_id=node_id, title=title,
                           message=message, started_at=db.now_iso())
        if cfg.notify_home_assistant:
            event.notified = await notify(f"HomeOrch: {title}", message, _notification_id(key))
        await db.save_alert(event)

    for key, event in open_events.items():
        if key in current:
            continue
        event.resolved_at = db.now_iso()
        await db.save_alert(event)
        if event.notified:
            await _dismiss(key)


async def tick(now: Optional[float] = None) -> None:
    ts = now or time.time()
    results = await collect(now)
    sensors = 0
    try:
        sensors = await datahealth.collect_sensors(int(ts))
    except Exception:  # noqa: BLE001 - node metrics and alerts go on without the sensors
        logger.exception("Sampling Home Assistant sensors failed")
    await db.save_heartbeat(int(ts), len(results), sensors)
    # Hourly node/container rollups first: Data Health's daily rollup reads them.
    await housekeeping(now)
    try:
        await datahealth.tick(ts, await get_alert_settings())
    except Exception:  # noqa: BLE001
        logger.exception("Data Health checks failed")
    await evaluate_alerts(results, now)


async def run_forever() -> None:
    await asyncio.sleep(30)  # let start-up finish first
    while True:
        started = time.monotonic()
        try:
            await tick()
        except Exception:  # noqa: BLE001
            logger.exception("Insights sampling failed")
        await asyncio.sleep(max(5.0, SAMPLE_SECONDS - (time.monotonic() - started)))


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------

def _since(range_: MetricRange, now: Optional[float]) -> Tuple[int, int, bool]:
    seconds, bucket, hourly = RANGES[range_]
    return int((now or time.time()) - seconds), bucket, hourly


async def node_history(node_id: str, range_: MetricRange, now: Optional[float] = None) -> NodeMetricSeries:
    since, bucket, hourly = _since(range_, now)
    rows = await db.node_series(node_id, since, bucket, hourly)
    return NodeMetricSeries(node_id=node_id, range=range_, bucket_seconds=bucket,
                            points=[NodeMetricPoint(**_rounded(r)) for r in rows])


async def container_history(node_id: str, range_: MetricRange, now: Optional[float] = None,
                            limit: int = 12, only: Optional[str] = None) -> List[ContainerMetricSeries]:
    """The busiest containers on a node (by average CPU, then memory) with their series.

    With ``only``, just that container's series (no top-``limit`` cutoff)."""
    since, bucket, hourly = _since(range_, now)
    by_name: Dict[str, ContainerMetricSeries] = {}
    restarts: Dict[str, int] = {}
    for r in await db.container_series(node_id, since, bucket, hourly):
        if only is not None and r["name"] != only:
            continue
        series = by_name.setdefault(r["name"], ContainerMetricSeries(name=r["name"]))
        series.points.append(ContainerMetricPoint(**_rounded(
            {k: r[k] for k in ("ts", "cpu_percent", "mem_mb", "net_rx_bps", "net_tx_bps")})))
        restarts[r["name"]] = restarts.get(r["name"], 0) + int(r["restarts"] or 0)

    for name, series in by_name.items():
        cpus = [p.cpu_percent for p in series.points if p.cpu_percent is not None]
        mems = [p.mem_mb for p in series.points if p.mem_mb is not None]
        series.avg_cpu_percent = round(sum(cpus) / len(cpus), 1) if cpus else None
        series.avg_mem_mb = round(sum(mems) / len(mems), 1) if mems else None
        series.restarts = restarts.get(name, 0)
    ranked = sorted(by_name.values(), key=lambda s: (-(s.avg_cpu_percent or 0), -(s.avg_mem_mb or 0), s.name))
    return ranked[:limit]


def _rounded(row: dict) -> dict:
    return {k: (round(v, 2) if isinstance(v, float) else v) for k, v in row.items()}


def _minutes(start: Optional[str], end: Optional[str]) -> Optional[float]:
    try:
        return (datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds() / 60
    except (TypeError, ValueError):
        return None


def _stats(items: List[Tuple[bool, Optional[float]]]) -> ActivityStats:
    durations = [d for _, d in items if d is not None and d >= 0]
    return ActivityStats(
        total=len(items),
        failed=sum(1 for failed, _ in items if failed),
        avg_minutes=round(sum(durations) / len(durations), 1) if durations else None,
    )


async def summary(days: int, sampling: bool, now: Optional[float] = None) -> InsightsSummary:
    now = now or time.time()
    since_ts = int(now - days * 86400)
    since_iso = datetime.fromtimestamp(since_ts, timezone.utc).isoformat(timespec="seconds")

    nodes = await db.get_all_nodes()
    stats = await db.node_overview(since_ts)
    insights = []
    for node in nodes:
        s = stats.get(node.id, {})
        disk = None
        if s.get("disk_total_gb") and s.get("disk_used_gb") is not None:
            disk = round(100.0 * s["disk_used_gb"] / s["disk_total_gb"], 1)
        insights.append(NodeInsight(
            node_id=node.id,
            node_name=node.name,
            online=bool(s["last_reachable"]) if s.get("last_reachable") is not None else None,
            uptime_percent=round(100.0 * s["uptime"], 1) if s.get("uptime") is not None else None,
            avg_cpu_percent=round(s["avg_cpu"], 1) if s.get("avg_cpu") is not None else None,
            peak_cpu_percent=round(s["peak_cpu"], 1) if s.get("peak_cpu") is not None else None,
            avg_mem_percent=round(s["avg_mem"], 1) if s.get("avg_mem") is not None else None,
            disk_percent=disk,
            last_sample=s.get("last_ts"),
        ))

    rows = await db.activity_rows(since_iso)
    daily: Dict[str, ActivityDay] = {}

    def day(iso: str) -> ActivityDay:
        key = iso[:10]
        return daily.setdefault(key, ActivityDay(day=key))

    deploys = []
    for d in rows["deploys"]:
        failed = d["status"] != "success"
        deploys.append((failed, None))
        entry = day(d["created_at"])
        entry.deploys += 1
        entry.failures += failed

    checks, installs = [], []
    for u in rows["updates"]:
        failed = u.status != "success"
        item = (failed, _minutes(u.started_at, u.finished_at))
        (checks if u.kind == "check" else installs if u.kind == "apply" else []).append(item)
        entry = day(u.started_at)
        entry.updates += 1
        entry.failures += failed

    ml = []
    for r in rows["ml_runs"]:
        if r.status in ("queued", "pending", "running"):
            continue
        failed = r.status in ("failed", "unknown")
        ml.append((failed, _minutes(r.created_at, r.finished_at)))
        entry = day(r.created_at)
        entry.ml_runs += 1
        entry.failures += failed

    jobs = []
    for j in rows["jobs"]:
        if j.status in ("queued", "pending", "running"):
            continue
        failed = j.status in ("failed", "unknown")
        jobs.append((failed, _minutes(j.started_at or j.created_at, j.finished_at)))
        entry = day(j.created_at)
        entry.jobs += 1
        entry.failures += failed

    # One entry per day in the range, oldest first, so the chart has no gaps.
    days_list = []
    start = datetime.fromtimestamp(since_ts, timezone.utc).date()
    end = datetime.fromtimestamp(now, timezone.utc).date()
    d = start
    while d <= end:
        key = d.isoformat()
        days_list.append(daily.get(key, ActivityDay(day=key)))
        d += timedelta(days=1)

    return InsightsSummary(
        days=days,
        sampling=sampling,
        nodes=insights,
        deploys=_stats(deploys),
        update_checks=_stats(checks),
        update_installs=_stats(installs),
        ml_runs=_stats(ml),
        jobs=_stats(jobs),
        daily=days_list,
    )

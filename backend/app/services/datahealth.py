"""
Data Health: how complete and believable HomeOrch's data is, and what it says.

- Home Assistant sensors you pick are sampled every minute next to the node metrics (one
  ``/api/states`` call), and each sampler run leaves a heartbeat, so time when HomeOrch was off
  is told apart from a source that didn't answer.
- Every few minutes the quality checks run over nodes, containers, tracked sensors and backup
  jobs (coverage, gaps, stale, stuck, unavailable, out of range, spikes, duplicates, overdue),
  and anomalies are flagged against each metric's normal for that hour of the week.
- Trends (disk full in N days) and week-over-week comparisons are computed on request.
- A weekly digest sums it up, optionally rewritten by an LLM, and can be sent to Home Assistant.

Retention: raw 7 days, hourly 90 days, daily and digests 1 year.
"""
import asyncio
import json
import logging
import statistics
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Tuple

import httpx

from app import database as db
from app.models import (
    AlertSettings, Anomaly, BackupJob, DataGap, DataHealthOverview, DataHealthSettings, DataHealthSettingsPublic,
    DataHealthTrends, Digest, HAEntityOption, HealthDay, HomeAssistantConfig, Node, QualityIssue, SeriesLine,
    SourceHealth, SourceSeries, TrackedSensor, Trend, WeekComparison,
)
from app.services import datahealth_stats as st
from app.services import homeassistant as ha

logger = logging.getLogger(__name__)

SETTINGS_KEY = "datahealth"
API_KEY_SECRET = "datahealth_llm_api_key"
EVALUATE_SECONDS = 300
RAW_RETENTION = timedelta(days=7)
HOURLY_RETENTION = timedelta(days=90)
DAILY_RETENTION = timedelta(days=365)
HEARTBEAT_RETENTION = timedelta(days=90)
ANOMALY_WINDOW = 15 * 60  # the "now" value is the average of the last 15 minutes
BASELINE_DAYS = 28
LLM_TIMEOUT = httpx.Timeout(10.0, read=90.0)
# Tests swap this for an httpx.MockTransport.
transport: Optional[httpx.AsyncBaseTransport] = None

# Latest evaluation (served by the overview) and the alert conditions it found.
_overview: Optional[DataHealthOverview] = None
_conditions: Dict[str, Tuple[str, str, str, str]] = {}
_last_evaluate = 0.0
_last_states: List[dict] = []
_ha_error = ""
_last_day_rollup: Optional[int] = None
_last_sensor_rollup: Optional[int] = None
_last_prune = 0.0
_lock = asyncio.Lock()


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------

async def get_settings() -> DataHealthSettings:
    raw = await db.get_setting(SETTINGS_KEY)
    cfg = DataHealthSettings.model_validate_json(raw) if raw else DataHealthSettings()
    cfg.llm.api_key = None
    return cfg


async def public_settings() -> DataHealthSettingsPublic:
    cfg = await get_settings()
    return DataHealthSettingsPublic(**cfg.model_dump(), has_api_key=await db.secret_exists(API_KEY_SECRET))


async def save_settings(cfg: DataHealthSettings) -> DataHealthSettingsPublic:
    key = cfg.llm.api_key
    if key is not None:
        if key.strip():
            await db.set_secret(API_KEY_SECRET, key.strip())
        else:
            await db.delete_secret(API_KEY_SECRET)
    stored = cfg.model_copy(deep=True)
    stored.llm.api_key = None
    # One entry per entity: the last one wins.
    stored.sensors = list({s.entity_id: s for s in stored.sensors}.values())
    states = {s.get("entity_id"): s for s in _last_states}
    for sensor in stored.sensors:
        if not sensor.unit:
            sensor.unit = ((states.get(sensor.entity_id) or {}).get("attributes") or {}).get("unit_of_measurement") or ""
    await db.save_setting(SETTINGS_KEY, stored.model_dump_json())
    return await public_settings()


async def _ha_config() -> Optional[HomeAssistantConfig]:
    raw = await db.get_setting("homeassistant")
    cfg = HomeAssistantConfig.model_validate_json(raw) if raw else None
    return cfg if cfg and cfg.url and cfg.token else None


async def ha_entities() -> List[HAEntityOption]:
    """Entities that can be tracked: sensors, binary sensors, media players, device trackers, climate."""
    cfg = await _ha_config()
    if not cfg:
        raise ha.HomeAssistantError("Connect Home Assistant first (Apps > Home Assistant).", 400)
    states = await ha._request(cfg, "GET", "/api/states")
    out = []
    for s in states:
        entity_id = s.get("entity_id", "")
        if entity_id.split(".", 1)[0] not in ("sensor", "binary_sensor", "media_player", "device_tracker", "climate"):
            continue
        attrs = s.get("attributes") or {}
        out.append(HAEntityOption(
            entity_id=entity_id, name=attrs.get("friendly_name") or entity_id, state=str(s.get("state", "")),
            unit=attrs.get("unit_of_measurement") or "", device_class=attrs.get("device_class") or "",
        ))
    return sorted(out, key=lambda e: (e.name.lower(), e.entity_id))


# ---------------------------------------------------------------------------
# Sampling (called from the Insights loop every minute)
# ---------------------------------------------------------------------------

def _parse_ts(value: Optional[str]) -> Optional[int]:
    if not value:
        return None
    try:
        return int(datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp())
    except ValueError:
        return None


def sensor_rows(states: List[dict], tracked: List[TrackedSensor], ts: int) -> List[dict]:
    by_id = {s.get("entity_id"): s for s in states}
    rows = []
    for t in tracked:
        s = by_id.get(t.entity_id)
        if s is None:
            rows.append({"entity_id": t.entity_id, "ts": ts, "value": None, "state": "missing"})
            continue
        state = str(s.get("state", ""))
        value = st.parse_number(state)
        # last_reported (HA 2024.3+) moves on every report, last_updated only on a change.
        changed = _parse_ts(s.get("last_changed")) or _parse_ts(s.get("last_updated"))
        reported = max(filter(None, [_parse_ts(s.get("last_reported")), _parse_ts(s.get("last_updated")), changed]),
                       default=None)
        rows.append({
            "entity_id": t.entity_id, "ts": ts, "value": value,
            "state": None if value is not None else state[:100],
            "updated_ts": reported, "changed_ts": changed,
        })
    return rows


async def collect_sensors(ts: int) -> int:
    """Samples the tracked HA sensors. Returns how many were stored."""
    global _last_states, _ha_error
    cfg = await get_settings()
    ha_cfg = await _ha_config()
    if not ha_cfg:
        _ha_error = "Home Assistant isn't connected." if cfg.sensors else ""
        return 0
    try:
        states = await ha._request(ha_cfg, "GET", "/api/states")
    except ha.HomeAssistantError as exc:
        _ha_error = exc.detail
        return 0
    _ha_error = ""
    _last_states = states
    rows = sensor_rows(states, cfg.sensors, ts)
    await db.save_sensor_samples(rows)
    return len(rows)


async def housekeeping(now: float) -> None:
    """Hourly sensor rollup, daily rollups of everything, pruning."""
    global _last_day_rollup, _last_sensor_rollup, _last_prune
    hour = int(now) // 3600 * 3600
    if _last_sensor_rollup != hour:
        last = await db.last_rolled_sensor_hour()
        since = int(now - RAW_RETENTION.total_seconds()) if last is None else min(last, hour - 3600)
        await db.roll_up_sensor_hours(since, hour)
        _last_sensor_rollup = hour
    day = int(now) // 86400 * 86400
    if _last_day_rollup != day:
        last = await db.last_rolled_day()
        since = int(now - HOURLY_RETENTION.total_seconds()) if last is None else min(last, day - 86400)
        await db.roll_up_days(since // 86400 * 86400, day)
        _last_day_rollup = day
    if now - _last_prune >= 3600:
        await db.prune_data_health(
            int(now - RAW_RETENTION.total_seconds()), int(now - HOURLY_RETENTION.total_seconds()),
            int(now - DAILY_RETENTION.total_seconds()), int(now - HEARTBEAT_RETENTION.total_seconds()),
        )
        _last_prune = now


# ---------------------------------------------------------------------------
# Quality checks
# ---------------------------------------------------------------------------

def _n(v: float) -> str:
    """A number for people: whole above 100, else at most one decimal."""
    return f"{v:.0f}" if abs(v) >= 100 else f"{v:.1f}".rstrip("0").rstrip(".")


def _lower(label: str) -> str:
    return label if label.isupper() else label.lower()


def _ago(seconds: float) -> str:
    minutes = int(seconds // 60)
    if minutes < 60:
        return f"{minutes} min"
    if minutes < 48 * 60:
        return f"{minutes // 60} h"
    return f"{minutes // 1440} days"


def score_source(source: SourceHealth) -> None:
    """Score 0-100 from coverage, minus points per problem; status from the worst problem."""
    if source.coverage_24h is None and source.last_seen is None and not source.issues:
        source.status, source.score = "unknown", None
        return
    score = 100.0 * (source.coverage_24h if source.coverage_24h is not None else 1.0)
    for issue in source.issues:
        if issue.kind == "gap":
            continue  # already counted through coverage
        score -= 30 if issue.severity == "fail" else 10
    source.score = int(max(0, min(100, round(score))))
    if any(i.severity == "fail" for i in source.issues) or source.score < 60:
        source.status = "fail"
    elif any(i.severity == "warn" for i in source.issues) or source.score < 90:
        source.status = "warn"
    else:
        source.status = "pass"


def _gap_issue(gaps: List[DataGap], since: int) -> Optional[QualityIssue]:
    recent = [g for g in gaps if g.end > since]
    if not recent:
        return None
    labels = {"homeorch_off": "HomeOrch was off", "offline": "offline", "unavailable": "unavailable",
              "missing": "no value"}
    totals: Dict[str, int] = {}
    for g in recent:
        totals[g.cause] = totals.get(g.cause, 0) + (g.end - max(g.start, since))
    parts = [f"{labels[c]} {_ago(sec)}" for c, sec in sorted(totals.items(), key=lambda x: -x[1])]
    return QualityIssue(kind="gap", severity="warn", ts=recent[-1].start,
                        message=f"{len(recent)} gap(s) in the last 24 h: " + ", ".join(parts))


def check_node(node: Node, rows: List[dict], heartbeats: List[int], now: int,
               cov: Dict[str, Optional[float]], duplicate_of: List[str]) -> SourceHealth:
    source = SourceHealth(id=f"node:{node.id}", kind="node", name=node.name, node_id=node.id,
                          coverage_24h=cov.get("24h"), coverage_7d=cov.get("7d"), coverage_30d=cov.get("30d"))
    if rows:
        start = max(rows[0]["ts"], now - int(RAW_RETENTION.total_seconds()))
        good = [r["ts"] for r in rows if r["reachable"]]
        bad = {r["ts"]: "offline" for r in rows if not r["reachable"]}
        source.gaps = list(reversed(st.find_gaps(start, now, [h for h in heartbeats if h >= start], good, bad)))[:30]
        last = rows[-1]
        source.last_seen = max(good) if good else None
        if last.get("disk_total_gb") and last.get("disk_used_gb") is not None:
            source.last_value = round(100.0 * last["disk_used_gb"] / last["disk_total_gb"], 1)
            source.unit = "% disk"
        if not last["reachable"]:
            down_since = last["ts"]
            for r in reversed(rows):
                if r["reachable"]:
                    break
                down_since = r["ts"]
            source.issues.append(QualityIssue(kind="unavailable", severity="fail", ts=down_since,
                                              message=f"Offline for {_ago(now - down_since)}"))
        day_ago = now - 86400
        weird = 0
        example = ""
        for r in rows:
            if r["ts"] < day_ago or not r["reachable"]:
                continue
            problems = []
            if r["cpu_percent"] is not None and not -0.5 <= r["cpu_percent"] <= 100.5:
                problems.append(f"CPU {r['cpu_percent']:g}%")
            if r["mem_used_mb"] is not None and r["mem_total_mb"] and r["mem_used_mb"] > r["mem_total_mb"] * 1.01:
                problems.append("memory used above total")
            if r["disk_used_gb"] is not None and r["disk_total_gb"] and r["disk_used_gb"] > r["disk_total_gb"] * 1.01:
                problems.append("disk used above size")
            if r["gpu_temp_c"] is not None and not 0 <= r["gpu_temp_c"] <= 120:
                problems.append(f"GPU {r['gpu_temp_c']:g} °C")
            if problems:
                weird += 1
                example = example or ", ".join(problems)
        if weird:
            source.issues.append(QualityIssue(kind="out_of_range", severity="warn",
                                              message=f"{weird} impossible reading(s) in 24 h ({example})"))
        gap = _gap_issue(source.gaps, day_ago)
        if gap:
            source.issues.append(gap)
    if duplicate_of:
        source.issues.append(QualityIssue(kind="duplicate", severity="warn",
                                          message="Same host as " + ", ".join(duplicate_of)))
    score_source(source)
    return source


def check_sensor(sensor: TrackedSensor, rows: List[dict], heartbeats: List[int], now: int,
                 cov: Dict[str, Optional[float]], unit: str, name: str, duplicates: List[str]) -> SourceHealth:
    source = SourceHealth(id=f"sensor:{sensor.entity_id}", kind="sensor", name=sensor.label or name, unit=unit,
                          coverage_24h=cov.get("24h"), coverage_7d=cov.get("7d"), coverage_30d=cov.get("30d"))
    if not rows:
        source.issues.append(QualityIssue(kind="gap", severity="warn", message="No samples yet"))
        source.status = "unknown"
        return source

    def is_good(r: dict) -> bool:
        return r["value"] is not None or (r["state"] is not None and r["state"] not in db.BAD_STATES)

    start = max(rows[0]["ts"], now - int(RAW_RETENTION.total_seconds()))
    good = [r["ts"] for r in rows if is_good(r)]
    bad = {r["ts"]: "unavailable" for r in rows if not is_good(r)}
    source.gaps = list(reversed(st.find_gaps(start, now, [h for h in heartbeats if h >= start], good, bad)))[:30]
    last = rows[-1]
    source.last_value, source.last_state = last["value"], last["state"]
    source.last_seen = last.get("updated_ts") or (max(good) if good else None)

    if not is_good(last):
        bad_since = last["ts"]
        for r in reversed(rows):
            if is_good(r):
                break
            bad_since = r["ts"]
        if last.get("changed_ts"):  # HA knows when it went unavailable, even before we tracked it
            bad_since = min(bad_since, last["changed_ts"])
        minutes = (now - bad_since) / 60
        what = "missing from Home Assistant" if last["state"] == "missing" else last["state"]
        source.issues.append(QualityIssue(
            kind="unavailable", severity="fail" if minutes >= sensor.stale_minutes else "warn", ts=bad_since,
            message=f"{what.capitalize()} for {_ago(now - bad_since)}"))
    elif last.get("updated_ts") and now - last["updated_ts"] > sensor.stale_minutes * 60:
        source.issues.append(QualityIssue(
            kind="stale", severity="fail", ts=last["updated_ts"],
            message=f"No report from Home Assistant for {_ago(now - last['updated_ts'])} "
                    f"(expected every {sensor.stale_minutes} min)"))
    elif sensor.stuck_hours and last["value"] is not None and last.get("changed_ts") \
            and now - last["changed_ts"] > sensor.stuck_hours * 3600:
        source.issues.append(QualityIssue(
            kind="stuck", severity="warn", ts=last["changed_ts"],
            message=f"Value stuck at {last['value']:g}{unit} for {_ago(now - last['changed_ts'])}"))

    day_ago = now - 86400
    numeric = [(r["ts"], r["value"]) for r in rows if r["value"] is not None and r["ts"] >= day_ago]
    if numeric:
        lo, hi = st.value_range(unit, sensor.min_value, sensor.max_value)
        problems = [(ts, why) for ts, v in numeric if (why := st.out_of_range(v, unit, lo, hi))]
        if problems:
            latest_bad = problems[-1][0] == numeric[-1][0]
            source.issues.append(QualityIssue(
                kind="out_of_range", severity="fail" if latest_bad else "warn", ts=problems[-1][0],
                message=f"{len(problems)} reading(s) out of range in 24 h ({problems[-1][1]})"))
        spikes = st.find_spikes(numeric)
        if spikes:
            ts, v, expected = spikes[-1]
            source.issues.append(QualityIssue(
                kind="spike", severity="warn", ts=ts,
                message=f"{len(spikes)} spike(s) in 24 h, e.g. {v:g}{unit} where about {expected:.3g}{unit} was expected"))
    gap = _gap_issue(source.gaps, day_ago)
    if gap:
        source.issues.append(gap)
    if duplicates:
        source.issues.append(QualityIssue(kind="duplicate", severity="warn",
                                          message="Looks like a copy of " + ", ".join(duplicates)))
    score_source(source)
    return source


def check_backup(job: BackupJob, node_name: str, now: datetime) -> SourceHealth:
    from app.services.backup_service import is_overdue
    from app.services.update_service import parse_time

    source = SourceHealth(id=f"backup:{job.id}", kind="backup", name=job.name, node_id=job.node_id)
    success = parse_time(job.last_success_at)
    source.last_seen = int(success.timestamp()) if success else None
    source.last_state = job.last_status
    if is_overdue(job, now):
        when = f"since {_ago((now - success).total_seconds())} ago" if success else "ever"
        source.issues.append(QualityIssue(kind="backup_overdue", severity="fail", ts=source.last_seen,
                                          message=f"No successful backup {when} on {node_name}"))
    elif job.last_status in ("error", "warning"):
        what = "failed" if job.last_status == "error" else "finished with warnings"
        source.issues.append(QualityIssue(kind="backup_failed", severity="warn",
                                          message=f"Last run {what}: {job.last_summary[:160] or 'see Backups'}"))
    if not source.issues and not success:
        source.status = "unknown"
        return source
    source.score = 100 - sum(30 if i.severity == "fail" else 10 for i in source.issues)
    source.status = "fail" if any(i.severity == "fail" for i in source.issues) else \
        "warn" if source.issues else "pass"
    return source


# ---------------------------------------------------------------------------
# Anomalies
# ---------------------------------------------------------------------------

def _mean(values: List[float]) -> Optional[float]:
    return sum(values) / len(values) if values else None


def anomaly_inputs(hourly: Dict[str, List[dict]], recent: Dict[str, List[dict]], names: Dict[str, str],
                   units: Dict[str, str]) -> List[dict]:
    """Per metric: source, label, unit, floor, hourly history [(ts, v)] and the recent values."""
    metrics: Dict[str, dict] = {}

    def add(key: str, source_id: str, metric: str, label: str, unit: str, floor, ts: int,
            value: Optional[float], recent_value: bool) -> None:
        if value is None:
            return
        m = metrics.setdefault(key, {"source_id": source_id, "metric": metric, "label": label, "unit": unit,
                                     "floor": floor, "history": [], "recent": []})
        (m["recent"] if recent_value else m["history"]).append((ts, value) if not recent_value else value)

    for is_recent, data in ((False, hourly), (True, recent)):
        for r in data["nodes"]:
            sid = f"node:{r['node_id']}"
            add(f"{sid}|cpu", sid, "cpu", "CPU", "%", 10.0, r["ts"], r["cpu_percent"], is_recent)
            mem = 100.0 * r["mem_used_mb"] / r["mem_total_mb"] if r.get("mem_used_mb") is not None and r.get("mem_total_mb") else None
            add(f"{sid}|mem", sid, "mem", "Memory", "%", 5.0, r["ts"], mem, is_recent)
            add(f"{sid}|gpu_temp", sid, "gpu_temp", "GPU temperature", "°C", 8.0, r["ts"], r.get("gpu_temp_c"), is_recent)
        for r in data["containers"]:
            sid = f"container:{r['node_id']}/{r['name']}"
            add(f"{sid}|cpu", sid, "cpu", "CPU", "%", 10.0, r["ts"], r["cpu_percent"], is_recent)
            add(f"{sid}|mem", sid, "mem", "Memory", "MB", "mem", r["ts"], r["mem_mb"], is_recent)
        for r in data["sensors"]:
            sid = f"sensor:{r['entity_id']}"
            add(f"{sid}|value", sid, "value", names.get(sid, r["entity_id"]), units.get(sid, ""), "sensor", r["ts"],
                r["value"], is_recent)
    return list(metrics.values())


def find_anomalies(inputs: List[dict], now: int, names: Dict[str, str]) -> List[Anomaly]:
    found = []
    for m in inputs:
        if len(m["recent"]) < 5 or not m["history"]:
            continue
        history_values = [v for _, v in m["history"]]
        floor = m["floor"]
        if floor == "mem":
            floor = max(0.25 * statistics.median(history_values), 50.0)
        elif floor == "sensor":
            ordered = sorted(history_values)
            p10, p90 = ordered[len(ordered) // 10], ordered[(len(ordered) * 9) // 10]
            floor = max(0.05 * abs(statistics.median(ordered)), 0.5 * (p90 - p10), 0.1)
        band = st.baseline(m["history"], now, float(floor))
        if not band:
            continue
        current = _mean(m["recent"])
        expected, low, high = band
        if min(history_values) >= 0:  # CPU, memory, temperatures in a heated room...: no negative band
            low = max(0.0, low)
        if current is None or low <= current <= high:
            continue
        found.append(Anomaly(
            source_id=m["source_id"], source_name=names.get(m["source_id"], m["source_id"]), metric=m["metric"],
            label=m["label"], unit=m["unit"], ts=now, value=round(current, 2), expected=round(expected, 2),
            low=round(low, 2), high=round(high, 2), started=now,
        ))
    return found


async def track_anomalies(current: List[Anomaly], now: int) -> List[Anomaly]:
    """Opens, updates and closes anomaly events. Returns the open ones with their start times."""
    open_events = await db.open_anomaly_events()
    seen = set()
    out = []
    for a in current:
        key = f"{a.source_id}|{a.metric}"
        seen.add(key)
        existing = open_events.get(key)
        if existing:
            a.started = existing["anomaly"].started
            event_id = existing["id"]
        else:
            event_id = uuid.uuid4().hex
        await db.save_anomaly_event(event_id, key, a, None)
        out.append(a)
    for key, existing in open_events.items():
        if key not in seen:
            await db.save_anomaly_event(existing["id"], key, existing["anomaly"], now)
    return out


# ---------------------------------------------------------------------------
# Evaluation
# ---------------------------------------------------------------------------

async def _coverages(now: int, heartbeat_first_ever: Optional[int]) -> Dict[str, Dict[str, Optional[float]]]:
    out: Dict[str, Dict[str, Optional[float]]] = {}
    hb_all = await db.heartbeat_times(now - 30 * 86400)
    for label, days in (("24h", 1), ("7d", 7), ("30d", 30)):
        since = now - days * 86400
        counts = await db.coverage_counts(since)
        for key, c in counts.items():
            first = max(since, c["first"] or since)
            beats = sum(1 for t in hb_all if t >= first)
            out.setdefault(key, {})[label] = st.coverage(c["good"], beats)
    return out


def _names(nodes: List[Node], sensors: List[TrackedSensor], states: Dict[str, dict]) -> Tuple[Dict[str, str], Dict[str, str]]:
    names: Dict[str, str] = {f"node:{n.id}": n.name for n in nodes}
    units: Dict[str, str] = {}
    for s in sensors:
        attrs = (states.get(s.entity_id) or {}).get("attributes") or {}
        names[f"sensor:{s.entity_id}"] = s.label or attrs.get("friendly_name") or s.entity_id
        units[f"sensor:{s.entity_id}"] = attrs.get("unit_of_measurement") or s.unit
    return names, units


async def evaluate(now: Optional[float] = None, alert_cfg: Optional[AlertSettings] = None,
                   sampling: bool = True) -> DataHealthOverview:
    """Runs every check, stores today's score and the alert conditions, sends a due digest."""
    global _overview, _conditions, _last_evaluate
    async with _lock:
        now_i = int(now or time.time())
        cfg = await get_settings()
        nodes = [n for n in await db.get_all_nodes() if n.os_type != "windows"]
        node_by_id = {n.id: n for n in await db.get_all_nodes()}
        states = {s.get("entity_id"): s for s in _last_states}
        names, units = _names(nodes, cfg.sensors, states)

        hb = await db.heartbeat_count(now_i - 86400)
        heartbeats = await db.heartbeat_times(now_i - int(RAW_RETENTION.total_seconds()))
        cov = await _coverages(now_i, hb["first_ever"])

        sources: List[SourceHealth] = []
        # HomeOrch's own sampler: minutes it ran in the last 24 h (since it first ran).
        first = max(now_i - 86400, hb["first_ever"] or now_i)
        expected = (now_i - first) / 60
        uptime = round(min(1.0, hb["count"] / expected), 4) if expected >= 10 else None
        sampler = SourceHealth(id="homeorch:sampler", kind="node", name="HomeOrch sampler", coverage_24h=uptime,
                               last_seen=heartbeats[-1] if heartbeats else None)
        if heartbeats:
            start = max(heartbeats[0], now_i - int(RAW_RETENTION.total_seconds()))
            sampler.gaps = list(reversed(st.find_gaps(start, now_i, heartbeats, heartbeats)))[:30]
            gap = _gap_issue(sampler.gaps, now_i - 86400)
            if gap:
                sampler.issues.append(gap)
        elif sampling:
            sampler.issues.append(QualityIssue(kind="gap", severity="warn", message="The sampler hasn't run yet"))
        else:
            sampler.issues.append(QualityIssue(kind="gap", severity="fail",
                                               message="Sampling is off (HOMEORCH_METRICS_SAMPLER=false)"))
        score_source(sampler)
        sources.append(sampler)

        # Nodes
        hosts: Dict[str, List[Node]] = {}
        for n in nodes:
            hosts.setdefault(n.hostname.lower(), []).append(n)
        rows_by_node: Dict[str, List[dict]] = {}
        for r in await db.node_raw_rows(now_i - int(RAW_RETENTION.total_seconds())):
            rows_by_node.setdefault(r["node_id"], []).append(r)
        for n in nodes:
            dups = [o.name for o in hosts[n.hostname.lower()] if o.id != n.id]
            sources.append(check_node(n, rows_by_node.get(n.id, []), heartbeats, now_i,
                                      cov.get(f"node:{n.id}", {}), dups))

        # Containers: last seen against their node, restarts in 24 h
        last_node_ok = {n.id: (rows_by_node.get(n.id) or [{}])[-1] for n in nodes}
        for c in await db.container_latest(now_i - 86400):
            node = node_by_id.get(c["node_id"])
            if not node:
                continue
            sid = f"container:{c['node_id']}/{c['name']}"
            names[sid] = f"{c['name']} on {node.name}"
            src = SourceHealth(id=sid, kind="container", name=c["name"], node_id=node.id, last_seen=c["last_ts"],
                               last_value=c["cpu_percent"], unit="% CPU")
            node_last = last_node_ok.get(node.id) or {}
            if node_last.get("reachable") and node_last["ts"] - c["last_ts"] > 600:
                src.issues.append(QualityIssue(kind="gap", severity="warn", ts=c["last_ts"],
                                               message=f"Not running for {_ago(now_i - c['last_ts'])}"))
            restarts = await db.restart_increase(node.id, c["name"], now_i - 86400)
            if restarts:
                src.issues.append(QualityIssue(kind="restarts", severity="fail" if restarts >= 5 else "warn",
                                               message=f"Restarted {restarts} time(s) in 24 h"))
            src.coverage_24h = None
            score_source(src)
            sources.append(src)

        # Tracked HA sensors
        dup_map = st.find_duplicate_entities(list(states.values()))
        sensor_rows_by_id: Dict[str, List[dict]] = {}
        for r in await db.sensor_raw_rows(now_i - int(RAW_RETENTION.total_seconds()),
                                          [s.entity_id for s in cfg.sensors]):
            sensor_rows_by_id.setdefault(r["entity_id"], []).append(r)
        for s in cfg.sensors:
            sid = f"sensor:{s.entity_id}"
            sources.append(check_sensor(s, sensor_rows_by_id.get(s.entity_id, []), heartbeats, now_i,
                                        cov.get(sid, {}), units.get(sid, ""), names.get(sid, s.entity_id),
                                        dup_map.get(s.entity_id, [])))

        # Backups
        now_dt = datetime.fromtimestamp(now_i, timezone.utc)
        for job in await db.list_backups("backup_jobs"):
            node = node_by_id.get(job.node_id)
            sources.append(check_backup(job, node.name if node else job.node_id, now_dt))
            names[f"backup:{job.id}"] = job.name

        # Anomalies
        hourly = await db.hourly_metric_rows(now_i - BASELINE_DAYS * 86400)
        recent = await db.recent_metric_rows(now_i - ANOMALY_WINDOW)
        tracked_ids = {s.entity_id for s in cfg.sensors}
        hourly["sensors"] = [r for r in hourly["sensors"] if r["entity_id"] in tracked_ids]
        recent["sensors"] = [r for r in recent["sensors"] if r["entity_id"] in tracked_ids]
        anomalies = await track_anomalies(find_anomalies(anomaly_inputs(hourly, recent, names, units), now_i, names), now_i)

        scored = [s.score for s in sources if s.score is not None]
        score = round(sum(scored) / len(scored)) if scored else None
        counts = {k: sum(1 for s in sources if s.status == k) for k in ("pass", "warn", "fail", "unknown")}
        status = "unknown" if score is None else "fail" if counts["fail"] else "warn" if counts["warn"] else "pass"
        today = datetime.fromtimestamp(now_i).date().isoformat()
        if score is not None:
            await db.save_health_day(today, json.dumps({"score": score, "counts": counts}))
        history = [HealthDay(day=d["day"], score=d["data"]["score"])
                   for d in await db.health_days((datetime.fromtimestamp(now_i).date() - timedelta(days=30)).isoformat())]
        digests = await db.list_digests(1)

        order = {"fail": 0, "warn": 1, "unknown": 2, "pass": 3}
        kind_order = {"node": 0, "sensor": 1, "container": 2, "backup": 3}
        sources.sort(key=lambda s: (order[s.status], kind_order[s.kind], s.name.lower()))
        _overview = DataHealthOverview(
            generated_at=now_i, sampling=sampling, score=score, status=status, homeorch_uptime_24h=uptime,
            counts=counts, sources=sources, anomalies=sorted(anomalies, key=lambda a: a.started),
            score_history=history, latest_digest=digests[0] if digests else None,
            sensors_configured=len(cfg.sensors), ha_error=_ha_error,
        )
        _conditions = await _alert_conditions(_overview, anomalies, alert_cfg, now_i)
        _last_evaluate = time.time() if now is None else now
    try:
        await maybe_send_digest(now_i, cfg, hb["first_ever"])
    except Exception:  # noqa: BLE001
        logger.exception("Data Health digest failed")
    return _overview


async def overview(sampling: bool = True) -> DataHealthOverview:
    if _overview is None:
        from app.services.insights import get_alert_settings
        return await evaluate(alert_cfg=await get_alert_settings(), sampling=sampling)
    return _overview


async def tick(now: float, alert_cfg: AlertSettings) -> None:
    """Called from the Insights loop each minute: evaluates every EVALUATE_SECONDS."""
    await housekeeping(now)
    if now - _last_evaluate >= EVALUATE_SECONDS or _overview is None:
        await evaluate(now, alert_cfg)


# ---------------------------------------------------------------------------
# Alerts
# ---------------------------------------------------------------------------

async def _alert_conditions(ov: DataHealthOverview, anomalies: List[Anomaly], cfg: Optional[AlertSettings],
                            now: int) -> Dict[str, Tuple[str, str, str, str]]:
    found: Dict[str, Tuple[str, str, str, str]] = {}
    if cfg is None or not cfg.enabled:
        return found
    for s in ov.sources:
        if s.kind == "sensor" and cfg.stale_sensors:
            issue = next((i for i in s.issues if i.kind in ("stale", "unavailable") and i.severity == "fail"), None)
            if issue:
                found[f"stale:{s.id.split(':', 1)[1]}"] = (
                    "stale", "", f"{s.name} has no data", f"{s.name}: {issue.message}. Check the device and its "
                                                          "Home Assistant integration.")
        if s.kind == "backup" and cfg.backup_overdue:
            issue = next((i for i in s.issues if i.kind == "backup_overdue"), None)
            if issue:
                found[f"backup:{s.id.split(':', 1)[1]}"] = (
                    "backup", s.node_id or "", f"Backup {s.name} is overdue", issue.message + ".")
    if cfg.disk_forecast_days:
        for t in (await trends(now)).trends:
            if t.metric == "disk" and t.days_to_limit is not None and t.days_to_limit <= cfg.disk_forecast_days:
                node_id = t.source_id.split(":", 1)[1]
                found[f"forecast:{node_id}"] = (
                    "forecast", node_id, f"Disk on {t.source_name} full in about {t.days_to_limit:.0f} days",
                    f"{t.source_name} is using {t.current:.0f} of {t.limit:.0f} GB and growing about "
                    f"{t.slope_per_day:.1f} GB a day.")
    if cfg.anomalies:
        for a in anomalies:
            if now - a.started >= cfg.anomaly_minutes * 60:
                direction = "high" if a.value > a.high else "low"
                found[f"anomaly:{a.source_id}|{a.metric}"] = (
                    "anomaly", a.source_id.split(":", 1)[1].split("/")[0] if a.source_id.startswith(("node:", "container:")) else "",
                    f"Unusual {_lower(a.label)} on {a.source_name}",
                    f"{a.label} on {a.source_name} has been {direction} for {_ago(now - a.started)}: "
                    f"{_n(a.value)} {a.unit}, normally about {_n(a.expected)} {a.unit} at this time.")
    return found


def alert_conditions() -> Dict[str, Tuple[str, str, str, str]]:
    return dict(_conditions)


# ---------------------------------------------------------------------------
# Trends and comparisons
# ---------------------------------------------------------------------------

def _daily_points(rows: List[dict], value) -> List[Tuple[int, float]]:
    pts = []
    for r in rows:
        v = value(r)
        if v is not None:
            pts.append((r["ts"], float(v)))
    return pts


async def trends(now: Optional[float] = None) -> DataHealthTrends:
    now_i = int(now or time.time())
    cfg = await get_settings()
    nodes = [n for n in await db.get_all_nodes() if n.os_type != "windows"]
    states = {s.get("entity_id"): s for s in _last_states}
    names, units = _names(nodes, cfg.sensors, states)
    daily = await db.daily_metric_rows(now_i - 60 * 86400)
    hourly = await db.hourly_metric_rows(now_i - 14 * 86400)
    latest_rows: Dict[str, dict] = {}
    for r in await db.node_raw_rows(now_i - 3600):
        if r["reachable"]:
            latest_rows[r["node_id"]] = r

    out = DataHealthTrends()
    for n in nodes:
        sid = f"node:{n.id}"
        d_rows = [r for r in daily["nodes"] if r["node_id"] == n.id]
        h_rows = [r for r in hourly["nodes"] if r["node_id"] == n.id]
        latest = latest_rows.get(n.id)
        for metric, label, unit, value, limit_of in (
            ("disk", "Disk used", "GB", lambda r: r.get("disk_used_gb"), lambda r: r.get("disk_total_gb")),
            ("mem", "Memory used", "%",
             lambda r: 100.0 * r["mem_used_mb"] / r["mem_total_mb"] if r.get("mem_used_mb") is not None and r.get("mem_total_mb") else None,
             lambda r: 100.0),
        ):
            pts = _daily_points(d_rows, value)
            if len(pts) < 3:  # young install: use hourly values
                pts = _daily_points(h_rows, value)
            if latest and value(latest) is not None:
                pts.append((latest["ts"], float(value(latest))))
            if not pts:
                continue
            limit = limit_of(latest or (d_rows[-1] if d_rows else h_rows[-1] if h_rows else {}))
            slope, days = st.days_to_limit(pts, float(limit)) if limit else (None, None)
            spark = _daily_points(d_rows, value) or pts
            out.trends.append(Trend(
                source_id=sid, source_name=n.name, metric=metric, label=label, unit=unit,
                current=round(pts[-1][1], 1), slope_per_day=round(slope, 3) if slope is not None else None,
                limit=round(float(limit), 1) if limit else None, days_to_limit=days,
                points=[(ts, round(v, 2)) for ts, v in spark[-60:]],
            ))
    for s in cfg.sensors:
        sid = f"sensor:{s.entity_id}"
        pts = [(r["ts"], r["value"]) for r in daily["sensors"] if r["entity_id"] == s.entity_id]
        if len(pts) < 3:
            pts = [(r["ts"], r["value"]) for r in hourly["sensors"] if r["entity_id"] == s.entity_id and r["value"] is not None]
        if len(pts) < 3:
            continue
        fit = st.linear_fit([(ts / 86400, v) for ts, v in pts])
        out.trends.append(Trend(
            source_id=sid, source_name=names.get(sid, s.entity_id), metric="value", label="Long-term trend",
            unit=units.get(sid, ""), current=round(pts[-1][1], 2),
            slope_per_day=round(fit[0], 4) if fit else None, points=[(ts, round(v, 2)) for ts, v in pts[-60:]],
        ))

    out.comparisons = compare_weeks(hourly, now_i, names, units, cfg)
    return out


def _weighted(rows: List[dict], value, weight=lambda r: 1.0) -> Optional[float]:
    num = den = 0.0
    for r in rows:
        v = value(r)
        if v is None:
            continue
        w = weight(r)
        num += v * w
        den += w
    return num / den if den else None


def compare_weeks(hourly: Dict[str, List[dict]], now: int, names: Dict[str, str], units: Dict[str, str],
                  cfg: DataHealthSettings) -> List[WeekComparison]:
    week_ago, two_weeks = now - 7 * 86400, now - 14 * 86400

    def split(rows: List[dict]) -> Tuple[List[dict], List[dict]]:
        return [r for r in rows if r["ts"] >= week_ago], [r for r in rows if two_weeks <= r["ts"] < week_ago]

    out: List[WeekComparison] = []

    def add(sid: str, name: str, metric: str, label: str, unit: str, this: Optional[float], last: Optional[float]) -> None:
        if this is None and last is None:
            return
        change = None
        if this is not None and last not in (None, 0):
            change = round(100.0 * (this - last) / abs(last), 1)
        out.append(WeekComparison(source_id=sid, source_name=name, metric=metric, label=label, unit=unit,
                                  this_week=None if this is None else round(this, 2),
                                  last_week=None if last is None else round(last, 2), change_percent=change))

    by_node: Dict[str, List[dict]] = {}
    for r in hourly["nodes"]:
        by_node.setdefault(r["node_id"], []).append(r)
    for node_id, rows in by_node.items():
        sid = f"node:{node_id}"
        if sid not in names:
            continue
        this, last = split(rows)
        w = lambda r: r["samples"] or 0  # noqa: E731
        add(sid, names[sid], "uptime", "Uptime", "%",
            *(100 * x if x is not None else None for x in (_weighted(this, lambda r: r["reachable"], w),
                                                           _weighted(last, lambda r: r["reachable"], w))))
        add(sid, names[sid], "cpu", "Average CPU", "%",
            _weighted(this, lambda r: r["cpu_percent"], w), _weighted(last, lambda r: r["cpu_percent"], w))
        mem = lambda r: 100.0 * r["mem_used_mb"] / r["mem_total_mb"] if r.get("mem_used_mb") is not None and r.get("mem_total_mb") else None  # noqa: E731
        add(sid, names[sid], "mem", "Average memory", "%", _weighted(this, mem, w), _weighted(last, mem, w))

    by_ctr: Dict[str, List[dict]] = {}
    for r in hourly["containers"]:
        by_ctr.setdefault(f"container:{r['node_id']}/{r['name']}", []).append(r)
    ranked = sorted(by_ctr.items(), key=lambda kv: -(_weighted(split(kv[1])[0], lambda r: r["cpu_percent"]) or 0))
    for sid, rows in ranked[:10]:
        this, last = split(rows)
        name = sid.split("/", 1)[1]
        add(sid, name, "cpu", "Average CPU", "%", _weighted(this, lambda r: r["cpu_percent"]),
            _weighted(last, lambda r: r["cpu_percent"]))
        add(sid, name, "restarts", "Restarts", "", float(sum(r["restarts"] or 0 for r in this)),
            float(sum(r["restarts"] or 0 for r in last)))

    tracked = {s.entity_id for s in cfg.sensors}
    by_sensor: Dict[str, List[dict]] = {}
    for r in hourly["sensors"]:
        if r["entity_id"] in tracked:
            by_sensor.setdefault(r["entity_id"], []).append(r)
    for entity_id, rows in by_sensor.items():
        sid = f"sensor:{entity_id}"
        this, last = split(rows)
        if any(r["value"] is not None for r in rows):
            add(sid, names.get(sid, entity_id), "value", "Average", units.get(sid, ""),
                _weighted(this, lambda r: r["value"], lambda r: r["good"] or 0),
                _weighted(last, lambda r: r["value"], lambda r: r["good"] or 0))
        else:  # text states: hours in an active state (playing, on, home...)
            add(sid, names.get(sid, entity_id), "active_hours", "Active hours", "h",
                sum(r["active"] for r in this) / 60.0 if this else None,
                sum(r["active"] for r in last) / 60.0 if last else None)
    return out


# ---------------------------------------------------------------------------
# Series for one source (charts with gaps and anomalies)
# ---------------------------------------------------------------------------

SERIES_RANGES = {"24h": (86400, 300), "7d": (7 * 86400, 3600), "30d": (30 * 86400, 3 * 3600)}


async def source_series(source_id: str, range_: str, now: Optional[float] = None) -> SourceSeries:
    from app.services import insights

    now_i = int(now or time.time())
    seconds, bucket = SERIES_RANGES[range_]
    since = now_i - seconds
    kind, _, ident = source_id.partition(":")
    ov = _overview
    source = next((s for s in ov.sources if s.id == source_id), None) if ov else None
    name = source.name if source else ident
    series = SourceSeries(source_id=source_id, name=name, bucket_seconds=bucket)
    if kind == "node":
        hist = await insights.node_history(ident, "24h" if range_ == "24h" else range_, now_i)  # type: ignore[arg-type]
        series.bucket_seconds = hist.bucket_seconds
        series.ts = [p.ts for p in hist.points]
        series.lines = [
            SeriesLine(label="CPU", unit="%", values=[p.cpu_percent for p in hist.points]),
            SeriesLine(label="Memory", unit="%", values=[
                round(100.0 * p.mem_used_mb / p.mem_total_mb, 1) if p.mem_used_mb is not None and p.mem_total_mb else None
                for p in hist.points]),
            SeriesLine(label="Disk", unit="%", values=[
                round(100.0 * p.disk_used_gb / p.disk_total_gb, 1) if p.disk_used_gb is not None and p.disk_total_gb else None
                for p in hist.points]),
        ]
    elif kind == "container":
        node_id, _, ctr = ident.partition("/")
        for c in await insights.container_history(node_id, "24h" if range_ == "24h" else range_, now_i, only=ctr):  # type: ignore[arg-type]
            if c.name == ctr:
                series.ts = [p.ts for p in c.points]
                series.lines = [SeriesLine(label="CPU", unit="%", values=[p.cpu_percent for p in c.points]),
                                SeriesLine(label="Memory", unit="MB", values=[p.mem_mb for p in c.points])]
        series.bucket_seconds = insights.RANGES["24h" if range_ == "24h" else range_][1]
    elif kind == "sensor":
        table = "raw" if range_ == "24h" else "hourly"
        rows = await db.sensor_series(ident, since, bucket, table)
        series.ts = [r["ts"] for r in rows]
        series.lines = [SeriesLine(label=name, unit=source.unit if source else "", values=[
            round(r["value"], 2) if r["value"] is not None else None for r in rows])]
    if source:
        series.gaps = [g for g in source.gaps if g.end > since]
    series.anomalies = await db.anomaly_events_since(since, source_id)
    return series


# ---------------------------------------------------------------------------
# Weekly digest
# ---------------------------------------------------------------------------

def digest_slot(now: int, weekday: int, hour: int) -> datetime:
    """The most recent digest time (local) at or before ``now``."""
    local = datetime.fromtimestamp(now).astimezone()
    slot = local.replace(hour=hour, minute=0, second=0, microsecond=0) - timedelta(days=(local.weekday() - weekday) % 7)
    if slot > local:
        slot -= timedelta(days=7)
    return slot


async def maybe_send_digest(now: int, cfg: DataHealthSettings, first_heartbeat: Optional[int]) -> Optional[Digest]:
    if not cfg.digest_enabled or not first_heartbeat or now - first_heartbeat < 86400:
        return None
    slot = digest_slot(now, cfg.digest_weekday, cfg.digest_hour)
    slot_ts = int(slot.timestamp())
    if now - slot_ts > 3 * 86400:  # HomeOrch was off on digest day and long after: skip that week
        return None
    latest = await db.list_digests(1)
    if latest and latest[0].period_end >= slot_ts:
        return None
    return await build_digest(now, send=cfg.digest_notify, period_end=slot_ts)


def digest_facts(ov: DataHealthOverview, tr: DataHealthTrends, anomalies: List[Anomaly], last_week_score: Optional[int],
                 backup_runs: List, uptime_week: Optional[float]) -> List[str]:
    facts = []
    if ov.score is not None:
        change = ""
        if last_week_score is not None:
            diff = ov.score - last_week_score
            change = f" ({'+' if diff >= 0 else ''}{diff} since last week)"
        facts.append(f"Data health score is {ov.score}/100{change}: {ov.counts.get('pass', 0)} sources fine, "
                     f"{ov.counts.get('warn', 0)} with warnings, {ov.counts.get('fail', 0)} failing.")
    if uptime_week is not None:
        missed = (1 - uptime_week) * 7 * 24
        facts.append(f"HomeOrch's sampler ran {100 * uptime_week:.0f}% of the week"
                     + (f" (about {missed:.0f} h without data)." if missed >= 1 else "."))
    bad = [s for s in ov.sources if s.status in ("fail", "warn") and s.issues]
    bad.sort(key=lambda s: (s.status != "fail", s.kind == "container"))
    for s in bad[:8]:
        main = next((i for i in s.issues if i.kind != "gap"), s.issues[0])
        verdict = "is failing" if s.status == "fail" else "has a warning"
        facts.append(f"{s.name} ({s.kind}) {verdict}: {main.message[0].lower() + main.message[1:]}.")
    worst = sorted(anomalies, key=lambda a: -abs(a.value - a.expected) / max(a.high - a.expected, 1e-9))[:5]
    for a in worst:
        when = datetime.fromtimestamp(a.started).strftime("%a %H:%M")
        facts.append(f"Unusual {_lower(a.label)} on {a.source_name} from {when}: {_n(a.value)} {a.unit} "
                     f"vs about {_n(a.expected)} {a.unit} normally.")
    for t in tr.trends:
        if t.metric == "disk" and t.days_to_limit is not None and t.days_to_limit <= 60:
            facts.append(f"Disk on {t.source_name} is forecast to be full in about {t.days_to_limit:.0f} days "
                         f"({t.current:.0f} of {t.limit:.0f} GB, +{t.slope_per_day:.1f} GB/day).")
    ok = sum(1 for r in backup_runs if r.status == "success")
    failed = [r for r in backup_runs if r.status == "error"]
    if backup_runs:
        facts.append(f"Backups this week: {ok} succeeded, {len(failed)} failed.")
    flagged = {s.id for s in bad[:8]}
    restarts = sorted((c for c in tr.comparisons if c.metric == "restarts" and (c.this_week or 0) > 0
                       and c.source_id not in flagged),
                      key=lambda c: -(c.this_week or 0))[:3]
    for c in restarts:
        facts.append(f"Container {c.source_name} restarted {c.this_week:.0f} times this week.")
    changes = sorted((c for c in tr.comparisons if c.change_percent is not None and abs(c.change_percent) >= 25
                      and c.metric not in ("restarts",) and (c.this_week or 0) + (c.last_week or 0) > 1),
                     key=lambda c: -abs(c.change_percent or 0))[:5]
    for c in changes:
        facts.append(f"{c.label} for {c.source_name}: {_n(c.this_week)} {c.unit} this week vs {_n(c.last_week)} {c.unit} "
                     f"last week ({'+' if (c.change_percent or 0) >= 0 else ''}{c.change_percent:.0f}%).")
    if not facts:
        facts.append("Not enough data yet for a summary.")
    return facts


def template_summary(facts: List[str], score: Optional[int]) -> str:
    head = f"Your homelab's data health score is {score}/100." if score is not None else "Weekly data health summary."
    problems = [f for f in facts[1:] if " is failing: " in f or " has a warning: " in f or f.startswith("Unusual")
                or "forecast" in f]
    if not problems:
        return head + " Nothing needs attention this week."
    more = f" Plus {len(problems) - 3} more in the details." if len(problems) > 3 else ""
    return head + " Worth a look: " + " ".join(problems[:3]) + more


async def _llm_target(cfg: DataHealthSettings) -> Optional[Tuple[str, str, Optional[str]]]:
    """(chat completions URL, model, API key) for the configured model, or None."""
    llm_cfg = cfg.llm
    if llm_cfg.kind == "none" or not llm_cfg.model:
        return None
    if llm_cfg.kind == "endpoint":
        from app.context import build_render_context
        from app.services import llm

        endpoints = llm.list_endpoints(await build_render_context()) + await db.list_external_endpoints()
        ep = next((e for e in endpoints if e.service_id == llm_cfg.service_id), None)
        if not ep:
            raise RuntimeError(f"The LLM endpoint '{llm_cfg.service_id}' isn't deployed any more")
        return f"{ep.base_url.rstrip('/')}/v1/chat/completions", llm_cfg.model, None
    if not llm_cfg.base_url:
        raise RuntimeError("Set the API base URL for the digest model")
    return f"{llm_cfg.base_url.rstrip('/')}/chat/completions", llm_cfg.model, await db.get_secret(API_KEY_SECRET)


async def llm_summary(cfg: DataHealthSettings, facts: List[str]) -> Optional[Tuple[str, str]]:
    target = await _llm_target(cfg)
    if not target:
        return None
    url, model, key = target
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    body = {
        "model": model,
        "messages": [
            {"role": "system", "content": (
                "You write a short weekly report about the data health of someone's homelab. Use only the facts "
                "given; never invent numbers. 4 to 6 sentences of plain, friendly language, most important first, "
                "ending with what to check, if anything. No headings, no lists, no markdown.")},
            {"role": "user", "content": "Facts for this week:\n" + "\n".join(f"- {f}" for f in facts)},
        ],
        "temperature": 0.3,
        "max_tokens": 400,
    }
    async with httpx.AsyncClient(timeout=LLM_TIMEOUT, transport=transport) as client:
        res = await client.post(url, json=body, headers=headers)
    if res.status_code >= 400:
        raise RuntimeError(f"{res.status_code}: {res.text.strip()[:200]}")
    text = res.json()["choices"][0]["message"]["content"].strip()
    return text, model


async def send_digest(digest: Digest, cfg: DataHealthSettings) -> bool:
    from app.services.update_service import notify

    title = "HomeOrch weekly data health"
    if not cfg.digest_notify_service:
        return await notify(title, digest.summary, "homeorch_data_health_digest")
    ha_cfg = await _ha_config()
    if not ha_cfg:
        return False
    service = cfg.digest_notify_service.split(".", 1)[1]
    try:
        await ha._request(ha_cfg, "POST", f"/api/services/notify/{service}",
                          json={"title": title, "message": digest.summary})
        return True
    except ha.HomeAssistantError as exc:
        logger.warning("Sending the digest to %s failed: %s", cfg.digest_notify_service, exc.detail)
        return False


async def build_digest(now: Optional[int] = None, send: bool = False, period_end: Optional[int] = None) -> Digest:
    now_i = int(now or time.time())
    cfg = await get_settings()
    ov = _overview or await evaluate(now_i)
    end = period_end or now_i
    start = end - 7 * 86400
    # Everything is bounded to the reporting week, so a digest caught up after downtime
    # doesn't count what happened after its slot.
    tr = await trends(end)
    anomalies = [a for a in await db.anomaly_events_since(start)
                 if a.started < end and (a.ongoing or a.ts - a.started >= 10 * 60)]
    week_ago_day = (datetime.fromtimestamp(end).date() - timedelta(days=7)).isoformat()
    days = await db.health_days(week_ago_day)
    last_week_score = days[0]["data"]["score"] if days and days[0]["day"] == week_ago_day else None
    hb = await db.heartbeat_count(start, end)
    first = max(start, hb["first_ever"] or end)
    uptime = min(1.0, hb["count"] / ((end - first) / 60)) if end - first >= 3600 else None
    start_iso = datetime.fromtimestamp(start, timezone.utc).isoformat(timespec="seconds")
    end_iso = datetime.fromtimestamp(end, timezone.utc).isoformat(timespec="seconds")
    runs = [r for r in await db.list_backup_runs(limit=500)
            if start_iso <= r.started_at < end_iso and r.kind == "backup"]
    facts = digest_facts(ov, tr, anomalies, last_week_score, runs, uptime)
    digest = Digest(id=uuid.uuid4().hex, created_at=db.now_iso(), period_start=start, period_end=end,
                    score=ov.score, facts=facts, summary=template_summary(facts, ov.score))
    try:
        result = await llm_summary(cfg, facts)
        if result:
            digest.summary, digest.model = result
    except Exception as exc:  # noqa: BLE001 - the template summary still goes out
        digest.llm_error = str(exc)[:300]
        logger.warning("Digest LLM summary failed: %s", exc)
    if send:
        digest.sent = await send_digest(digest, cfg)
    await db.save_digest(digest)
    if _overview is not None:
        _overview.latest_digest = digest
    return digest

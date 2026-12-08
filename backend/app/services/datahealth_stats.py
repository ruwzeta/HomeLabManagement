"""
Pure helpers for Data Health: gaps, coverage, spikes, value ranges, robust baselines, trends and
duplicate detection. No database or network access here, so every check is easy to test.
"""
import re
import statistics
from datetime import datetime
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

from app.models import DataGap

MIN_GAP_MINUTES = 3
# Robust z-score: how many "sigmas" (1.4826 x MAD) away from the median counts as unusual.
ANOMALY_SIGMAS = 4.0
SPIKE_SIGMAS = 6.0
MIN_BASELINE_POINTS = 6

TEMPERATURE_UNITS = {"°C", "°F", "C", "F"}
# Readings sensors commonly report when they fail rather than measure (DS18B20 power-on 85 °C,
# disconnected -127 °C, many sensors' -40 floor).
TEMPERATURE_ERROR_VALUES = {-127.0, -40.0, 85.0}  # °C
_CELSIUS_UNITS = {"°C", "C"}
DEFAULT_RANGES: Dict[str, Tuple[float, float]] = {
    "°C": (-30.0, 60.0),
    "°F": (-22.0, 140.0),
    "%": (0.0, 100.0),
}


# ---------------------------------------------------------------------------
# Gaps and coverage
# ---------------------------------------------------------------------------

def _minutes(times: Iterable[int]) -> Set[int]:
    return {int(t) // 60 for t in times}


def _covered(m: int, minutes: Set[int]) -> bool:
    # The sampler runs about every 60 s, so one minute bucket is now and then skipped by jitter:
    # a minute with samples on both sides counts as covered.
    return m in minutes or (m - 1 in minutes and m + 1 in minutes)


def find_gaps(start: int, end: int, heartbeats: Iterable[int], good: Iterable[int],
              bad: Optional[Dict[int, str]] = None, min_minutes: int = MIN_GAP_MINUTES) -> List[DataGap]:
    """Runs of minutes in [start, end) without a good sample, with their cause.

    ``heartbeats`` are the times the sampler ran, ``good`` the times the source gave a usable value,
    ``bad`` maps sample times to the cause when a sample was taken but unusable ("offline",
    "unavailable"). Minutes without a heartbeat are "homeorch_off"; the rest default to "missing".
    """
    hb, ok = _minutes(heartbeats), _minutes(good)
    bad_minutes = {int(t) // 60: cause for t, cause in (bad or {}).items()}
    gaps: List[DataGap] = []
    run_cause: Optional[str] = None
    run_start = 0
    first, last = start // 60, end // 60
    for m in range(first, last + 1):
        cause: Optional[str] = None
        if m < last and not _covered(m, ok):
            if not _covered(m, hb):
                cause = "homeorch_off"
            else:
                cause = bad_minutes.get(m) or bad_minutes.get(m - 1) or bad_minutes.get(m + 1) or "missing"
        if cause != run_cause:
            if run_cause is not None and m - run_start >= min_minutes:
                gaps.append(DataGap(start=run_start * 60, end=m * 60, cause=run_cause))  # type: ignore[arg-type]
            run_cause, run_start = cause, m
    return gaps


def coverage(good: float, heartbeats: int) -> Optional[float]:
    """Share of the sampler's runs in which the source gave a usable value (0-1)."""
    if heartbeats < 10:
        return None
    return round(min(1.0, max(0.0, good / heartbeats)), 4)


# ---------------------------------------------------------------------------
# Values: ranges and spikes
# ---------------------------------------------------------------------------

def value_range(unit: str, min_value: Optional[float], max_value: Optional[float]) -> Tuple[Optional[float], Optional[float]]:
    lo, hi = DEFAULT_RANGES.get(unit, (None, None))
    return (min_value if min_value is not None else lo, max_value if max_value is not None else hi)


def out_of_range(value: float, unit: str, lo: Optional[float], hi: Optional[float]) -> Optional[str]:
    """Why a value can't be right, or None."""
    celsius = value if unit in _CELSIUS_UNITS else (value - 32) * 5 / 9 if unit in TEMPERATURE_UNITS else None
    if celsius is not None and any(abs(celsius - e) < 0.05 for e in TEMPERATURE_ERROR_VALUES):
        return f"{value:g}{unit} is a common sensor error value"
    if lo is not None and value < lo:
        return f"{value:g}{unit} is below {lo:g}{unit}"
    if hi is not None and value > hi:
        return f"{value:g}{unit} is above {hi:g}{unit}"
    return None


def mad(values: Sequence[float], center: float) -> float:
    return statistics.median(abs(v - center) for v in values)


def find_spikes(points: Sequence[Tuple[int, float]], window: int = 2,
                sigmas: float = SPIKE_SIGMAS) -> List[Tuple[int, float, float]]:
    """Single readings far from both neighbours that come straight back (likely glitches).
    Returns (ts, value, expected) per spike."""
    values = [v for _, v in points]
    if len(values) < 2 * window + 1:
        return []
    ordered = sorted(values)
    p10, p90 = ordered[len(ordered) // 10], ordered[(len(ordered) * 9) // 10]
    spikes = []
    for i in range(window, len(values) - window):
        neighbours = values[i - window:i] + values[i + 1:i + window + 1]
        med = statistics.median(neighbours)
        spread = 1.4826 * mad(neighbours, med)
        floor = max(0.1 * abs(med), 0.5 * (p90 - p10), 1e-9)
        if abs(values[i] - med) > max(sigmas * spread, floor):
            spikes.append((points[i][0], values[i], med))
    return spikes


# ---------------------------------------------------------------------------
# Baselines and anomalies
# ---------------------------------------------------------------------------

def hour_of_week(ts: int) -> int:
    d = datetime.fromtimestamp(ts)  # local time (TZ): the homelab's daily rhythm follows the clock
    return d.weekday() * 24 + d.hour


def baseline(history: Sequence[Tuple[int, float]], now_ts: int, floor: float,
             neighbour_hours: int = 1, min_points: int = MIN_BASELINE_POINTS,
             sigmas: float = ANOMALY_SIGMAS) -> Optional[Tuple[float, float, float]]:
    """The normal band for this hour of the week: (median, low, high) from hourly values at the
    same hour of the week (plus neighbouring hours) in the history, or None while learning."""
    how = hour_of_week(now_ts)
    near = {(how + d) % 168 for d in range(-neighbour_hours, neighbour_hours + 1)}
    values = [v for ts, v in history if ts < now_ts - 3600 and hour_of_week(ts) in near]
    if len(values) < min_points:
        return None
    med = statistics.median(values)
    band = max(sigmas * 1.4826 * mad(values, med), floor)
    return med, med - band, med + band


# ---------------------------------------------------------------------------
# Trends
# ---------------------------------------------------------------------------

def linear_fit(points: Sequence[Tuple[float, float]]) -> Optional[Tuple[float, float]]:
    """Least-squares (slope, intercept) of y over x, or None with too few distinct points."""
    if len(points) < 3:
        return None
    n = len(points)
    mx = sum(x for x, _ in points) / n
    my = sum(y for _, y in points) / n
    sxx = sum((x - mx) ** 2 for x, _ in points)
    if sxx == 0:
        return None
    slope = sum((x - mx) * (y - my) for x, y in points) / sxx
    return slope, my - slope * mx


def days_to_limit(points: Sequence[Tuple[int, float]], limit: float, min_span_days: float = 0.5) -> Tuple[Optional[float], Optional[float]]:
    """(slope per day, days until the fitted line reaches ``limit``) from (ts, value) points.
    Days is None when the value isn't growing (or grows too slowly to matter)."""
    if len(points) < 3 or (points[-1][0] - points[0][0]) / 86400 < min_span_days:
        return None, None
    fit = linear_fit([(ts / 86400, v) for ts, v in points])
    if not fit:
        return None, None
    slope, _ = fit
    current = points[-1][1]
    if slope <= 1e-6 or current >= limit:
        return slope, (0.0 if current >= limit else None)
    days = (limit - current) / slope
    return slope, (round(days, 1) if days <= 3650 else None)


# ---------------------------------------------------------------------------
# Duplicates
# ---------------------------------------------------------------------------

_SUFFIX = re.compile(r"[_ ]\d+$")


def _base(text: str) -> str:
    return _SUFFIX.sub("", text.strip().lower())


def find_duplicate_entities(states: Sequence[dict]) -> Dict[str, List[str]]:
    """HA sensors that look like copies of each other: same unit and the same entity id or name
    apart from a trailing number (sensor.office_temp and sensor.office_temp_2). Returns
    entity id -> the other entity ids in its group."""
    groups: Dict[Tuple[str, str], Set[str]] = {}
    for s in states:
        entity_id = s.get("entity_id", "")
        if not entity_id.startswith("sensor."):
            continue
        attrs = s.get("attributes") or {}
        unit = attrs.get("unit_of_measurement") or ""
        if not unit:
            continue
        keys = {("id", _base(entity_id) + "|" + unit)}
        name = attrs.get("friendly_name")
        if name:
            keys.add(("name", _base(name) + "|" + unit))
        for key in keys:
            groups.setdefault(key, set()).add(entity_id)
    out: Dict[str, Set[str]] = {}
    for members in groups.values():
        if len(members) < 2:
            continue
        for m in members:
            out.setdefault(m, set()).update(members - {m})
    return {k: sorted(v) for k, v in out.items()}


def parse_number(state: Optional[str]) -> Optional[float]:
    if state is None:
        return None
    try:
        v = float(state)
    except (TypeError, ValueError):
        return None
    return v if v == v and v not in (float("inf"), float("-inf")) else None

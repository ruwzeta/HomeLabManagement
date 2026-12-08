"""
Synthetic history for the demo (HOMEORCH_SEED_DEMO=true), so Insights and Data Health have
something to show without a real homelab: 30 days of node, container and sensor data with a
HomeOrch outage, a node going offline, a stale sensor, a glitchy reading, a filling disk and an
unusual CPU load right now.
"""
import json
import math
import random
from datetime import datetime, timedelta
from typing import Dict, List, Optional

from app import database as db
from app.models import AlertSettings, DataHealthSettings, TrackedSensor

RAW_DAYS = 3
HISTORY_DAYS = 30
NODES = ["node-ubuntu-1", "node-ubuntu-2", "node-popos", "node-wsl"]
CONTAINER_MEM = {"jellyfin": 900, "sonarr": 310, "radarr": 290, "postgres": 520, "homeassistant-db": 260, "ollama": 5200}
MEM_TOTAL = {"node-ubuntu-1": 32000.0, "node-ubuntu-2": 16000.0, "node-popos": 64000.0, "node-wsl": 16000.0}
DISK_TOTAL = {"node-ubuntu-1": 4000.0, "node-ubuntu-2": 1000.0, "node-popos": 2000.0, "node-wsl": 500.0}
CONTAINERS = {"node-ubuntu-1": ["jellyfin", "sonarr", "radarr"], "node-ubuntu-2": ["postgres", "homeassistant-db"],
              "node-popos": ["ollama"]}
SENSORS = [
    TrackedSensor(entity_id="sensor.workspace_temperature", label="Workspace temperature", unit="°C",
                  stale_minutes=30, stuck_hours=6),
    TrackedSensor(entity_id="sensor.workspace_humidity", label="Workspace humidity", unit="%", stale_minutes=30),
    TrackedSensor(entity_id="sensor.garage_temperature", label="Garage temperature", unit="°C", stale_minutes=30),
    TrackedSensor(entity_id="sensor.dota_2_win_rate", label="Dota 2 win rate", unit="%", stale_minutes=1440),
    TrackedSensor(entity_id="media_player.ps5", label="PlayStation 5", stale_minutes=1440),
]


def _daily(ts: int, peak_hour: float = 20.0) -> float:
    """0..1 daily rhythm peaking at ``peak_hour`` local time."""
    h = datetime.fromtimestamp(ts).hour + datetime.fromtimestamp(ts).minute / 60
    return 0.5 + 0.5 * math.cos((h - peak_hour) / 24 * 2 * math.pi)


def node_values(node: str, ts: int, now: int, rnd: random.Random) -> Dict[str, Optional[float]]:
    days_ago = (now - ts) / 86400
    rhythm = _daily(ts, 20 if node != "node-popos" else 15)
    cpu = {"node-ubuntu-1": 8 + 25 * rhythm, "node-ubuntu-2": 12 + 10 * rhythm,
           "node-popos": 5 + 30 * rhythm, "node-wsl": 3 + 6 * rhythm}[node] + rnd.uniform(-3, 3)
    if node == "node-popos" and now - ts < 40 * 60:
        cpu = 93 + rnd.uniform(-3, 3)  # something has been busy for the last 40 minutes
    mem = MEM_TOTAL[node] * ({"node-ubuntu-1": 0.45, "node-ubuntu-2": 0.62, "node-popos": 0.3, "node-wsl": 0.5}[node]
                             + 0.08 * rhythm + rnd.uniform(-0.01, 0.01))
    disk = {"node-ubuntu-1": 3620 - 22 * days_ago, "node-ubuntu-2": 610 - 0.3 * days_ago,
            "node-popos": 1240 - 2 * days_ago, "node-wsl": 210.0}[node]
    return {
        "cpu_percent": round(max(0.5, min(100, cpu)), 1), "load_1": round(cpu / 25, 2),
        "mem_used_mb": round(mem), "mem_total_mb": MEM_TOTAL[node],
        "disk_used_gb": round(disk, 1), "disk_total_gb": DISK_TOTAL[node],
        "net_rx_bps": round(200000 + 3_000_000 * rhythm * rnd.random()),
        "net_tx_bps": round(80000 + 900_000 * rhythm * rnd.random()),
        "gpu_percent": round(60 * rhythm, 1) if node == "node-popos" else None,
        "gpu_mem_used_mb": 4200.0 if node == "node-popos" else None,
        "gpu_temp_c": round(45 + 25 * rhythm, 1) if node == "node-popos" else None,
        "containers_running": float(len(CONTAINERS.get(node, [])) + 4),
    }


def sensor_value(entity_id: str, ts: int, now: int, rnd: random.Random):
    """(value, state) for a sensor at a time."""
    if entity_id == "sensor.workspace_temperature":
        if abs(ts - (now - 20 * 3600)) < 30:
            return 85.0, None  # a glitch: the classic power-on value of a DS18B20
        return round(20.5 + 2.5 * _daily(ts, 16) + rnd.uniform(-0.15, 0.15), 1), None
    if entity_id == "sensor.workspace_humidity":
        return round(42 - 6 * _daily(ts, 16) + rnd.uniform(-0.5, 0.5), 1), None
    if entity_id == "sensor.garage_temperature":
        if now - ts < 3 * 3600:
            return None, "unavailable"  # its battery died three hours ago
        return round(6 + 4 * _daily(ts, 15) + rnd.uniform(-0.3, 0.3), 1), None
    if entity_id == "sensor.dota_2_win_rate":
        return round(51.2 + 0.4 * math.sin(ts / 86400), 1), None
    if entity_id == "media_player.ps5":
        h = datetime.fromtimestamp(ts).hour
        evening = 19 <= h < 22 and (ts // 86400) % 3 != 0
        weekend_bonus = datetime.fromtimestamp(ts).weekday() >= 5 and 14 <= h < 17
        recent_boost = now - ts < 7 * 86400 and h == 22
        return None, "playing" if evening or weekend_bonus or recent_boost else "off"
    return None, None


async def seed(now: Optional[int] = None) -> None:
    from app.services import datahealth

    rnd = random.Random(42)
    now = int(now or datetime.now().timestamp()) // 60 * 60
    outage = (now - 30 * 3600, now - 28 * 3600)  # HomeOrch itself was off for two hours
    offline = (now - 9 * 3600, now - 8 * 3600 - 20 * 60)  # Ubuntu Server 02 dropped off the network
    raw_start = now - RAW_DAYS * 86400
    hist_start = (now - HISTORY_DAYS * 86400) // 3600 * 3600

    # Heartbeats: one per minute for 30 days, except the outage.
    beats = [(ts, len(NODES), len(SENSORS)) for ts in range(hist_start, now, 60) if not outage[0] <= ts < outage[1]]
    async with db.connect() as conn:
        await conn.executemany("INSERT OR REPLACE INTO collector_runs (ts, nodes, sensors) VALUES (?, ?, ?)", beats)
        await conn.commit()

    # Raw samples for the last few days.
    node_rows: List[dict] = []
    ctr_rows: List[dict] = []
    sensor_rows: List[dict] = []
    restart = {"sonarr": 0}
    for ts in range(raw_start, now, 60):
        if outage[0] <= ts < outage[1]:
            continue
        for node in NODES:
            if node == "node-ubuntu-2" and offline[0] <= ts < offline[1]:
                node_rows.append({"node_id": node, "ts": ts, "reachable": 0.0})
                continue
            node_rows.append({"node_id": node, "ts": ts, "reachable": 1.0, **node_values(node, ts, now, rnd)})
            for name in CONTAINERS.get(node, []):
                if name == "sonarr" and now - ts < 5 * 3600 and ts % 3600 < 60:
                    restart["sonarr"] += 1
                ctr_rows.append({
                    "node_id": node, "name": name, "ts": ts,
                    "cpu_percent": round((15 if name in ("jellyfin", "ollama") else 2) * (0.3 + _daily(ts)) + rnd.uniform(0, 1), 1),
                    "mem_mb": CONTAINER_MEM[name] * (1 + 0.05 * rnd.random()),
                    "restart_count": restart["sonarr"] if name == "sonarr" else 0,
                })
        for s in SENSORS:
            value, state = sensor_value(s.entity_id, ts, now, rnd)
            reported = ts if s.entity_id != "sensor.garage_temperature" or now - ts >= 3 * 3600 else now - 3 * 3600
            sensor_rows.append({"entity_id": s.entity_id, "ts": ts, "value": value, "state": state,
                                "updated_ts": reported, "changed_ts": ts - 120 if value is not None else reported})
    await db.save_samples(node_rows, ctr_rows)
    await db.save_sensor_samples(sensor_rows)

    # Hourly history before the raw window (what the hourly rollup would have left behind).
    node_hourly, ctr_hourly, sensor_hourly = [], [], []
    for hour in range(hist_start, raw_start // 3600 * 3600, 3600):
        mid = hour + 1800
        for node in NODES:
            v = node_values(node, mid, now, rnd)
            node_hourly.append((node, hour, 1.0, *(v[c] for c in db.NODE_METRIC_COLUMNS), v["cpu_percent"], 60))
            for name in CONTAINERS.get(node, []):
                ctr_hourly.append((node, name, hour, round((15 if name in ("jellyfin", "ollama") else 2) * (0.3 + _daily(mid)), 1),
                                   CONTAINER_MEM[name] * 1.025, None, None, 1 if name == "sonarr" and hour % 86400 == 0 else 0))
        for s in SENSORS:
            value, state = sensor_value(s.entity_id, mid, now, rnd)
            active = 60 if state == "playing" else 0
            sensor_hourly.append((s.entity_id, hour, value, value, value, 60, 60, active))
    cols = ", ".join(db.NODE_METRIC_COLUMNS)
    async with db.connect() as conn:
        await conn.executemany(
            f"INSERT OR REPLACE INTO node_samples_hourly (node_id, ts, reachable, {cols}, cpu_max, samples) "
            f"VALUES ({', '.join('?' for _ in range(3 + len(db.NODE_METRIC_COLUMNS) + 2))})", node_hourly)
        await conn.executemany(
            "INSERT OR REPLACE INTO container_samples_hourly (node_id, name, ts, cpu_percent, mem_mb, net_rx_bps, "
            "net_tx_bps, restarts) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", ctr_hourly)
        await conn.executemany(
            "INSERT OR REPLACE INTO sensor_samples_hourly (entity_id, ts, value, value_min, value_max, samples, good, "
            "active) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", sensor_hourly)
        await conn.commit()
    await db.roll_up_hours(raw_start // 3600 * 3600, now // 3600 * 3600)
    await db.roll_up_sensor_hours(raw_start // 3600 * 3600, now // 3600 * 3600)
    await db.roll_up_days(hist_start // 86400 * 86400, now // 86400 * 86400)

    # A month of daily scores, and the settings.
    today = datetime.fromtimestamp(now).date()
    for d in range(HISTORY_DAYS, 0, -1):
        score = 88 + int(6 * math.sin(d / 4)) - (4 if d in (6, 7) else 0)
        await db.save_health_day((today - timedelta(days=d)).isoformat(), json.dumps({"score": score}))
    await datahealth.save_settings(DataHealthSettings(sensors=SENSORS))

    await datahealth.evaluate(now, AlertSettings())
    await datahealth.build_digest(now, period_end=now)

import asyncio
import json
from datetime import datetime, timezone

import httpx
import pytest

from app import database as db
from app.models import AlertSettings, DataHealthSettings, HomeAssistantConfig, TrackedSensor
from app.services import datahealth
from app.services import datahealth_stats as st
from app.services import homeassistant as ha
from app.services import insights

NOW = 1_800_000_000 // 3600 * 3600 + 1800


def iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).isoformat()


@pytest.fixture(autouse=True)
def reset_state(monkeypatch):
    monkeypatch.setattr(datahealth, "_overview", None)
    monkeypatch.setattr(datahealth, "_conditions", {})
    monkeypatch.setattr(datahealth, "_last_evaluate", 0.0)
    monkeypatch.setattr(datahealth, "_last_states", [])
    monkeypatch.setattr(datahealth, "_ha_error", "")
    monkeypatch.setattr(datahealth, "_last_day_rollup", None)
    monkeypatch.setattr(datahealth, "_last_sensor_rollup", None)
    monkeypatch.setattr(datahealth, "_last_prune", 0.0)
    monkeypatch.setattr(datahealth, "_lock", asyncio.Lock())
    sent = []

    async def fake_notify(title, message, notification_id):
        sent.append((title, message))
        return True

    monkeypatch.setattr("app.services.update_service.notify", fake_notify)
    return sent


# ---------------------------------------------------------------------------
# Pure checks
# ---------------------------------------------------------------------------

def test_find_gaps_labels_causes_and_ignores_jitter():
    start, end = 0, 120 * 60
    heartbeats = [m * 60 for m in range(120) if not 30 <= m < 50]  # HomeOrch off for 20 minutes
    heartbeats.remove(10 * 60)  # one skipped minute (jitter) is not a gap
    good = [t for t in heartbeats if not 70 * 60 <= t < 80 * 60]
    bad = {t: "offline" for t in heartbeats if 70 * 60 <= t < 80 * 60}
    gaps = st.find_gaps(start, end, heartbeats, good, bad)
    assert [(g.start // 60, g.end // 60, g.cause) for g in gaps] == [(30, 50, "homeorch_off"), (70, 80, "offline")]


def test_coverage_needs_enough_heartbeats():
    assert st.coverage(5, 5) is None
    assert st.coverage(90, 100) == 0.9
    assert st.coverage(120, 100) == 1.0


def test_out_of_range_defaults_and_error_values():
    lo, hi = st.value_range("%", None, None)
    assert (lo, hi) == (0.0, 100.0)
    assert "above" in st.out_of_range(104.0, "%", lo, hi)
    assert "error value" in st.out_of_range(85.0, "°C", *st.value_range("°C", None, None))
    assert st.out_of_range(21.5, "°C", *st.value_range("°C", None, None)) is None
    assert st.out_of_range(5.0, "W", *st.value_range("W", None, 3.0)) is not None
    # Error values are Celsius: 85 °F is a warm day, 185 °F is the 85 °C error value.
    assert st.out_of_range(85.0, "°F", *st.value_range("°F", None, None)) is None
    assert "error value" in st.out_of_range(185.0, "°F", None, None)


def test_find_spikes_flags_single_glitch_only():
    values = [21.0, 21.1, 21.0, 21.2, 35.0, 21.1, 21.0, 21.1, 21.3, 21.2, 21.4, 21.5]
    spikes = st.find_spikes(list(enumerate(values)))
    assert [(ts, v) for ts, v, _ in spikes] == [(4, 35.0)]
    # A real step change (stays up) isn't a spike.
    step = [10.0] * 6 + [20.0] * 6
    assert st.find_spikes(list(enumerate(step))) == []


def test_baseline_learns_hour_of_week():
    week = 7 * 86400
    history = [(NOW - k * week + d * 3600, 10.0 + d) for k in range(1, 5) for d in (-1, 0, 1)]
    med, low, high = st.baseline(history, NOW, floor=5.0)
    assert med == 10.0 and low <= 5.0 and high >= 15.0
    assert st.baseline(history[:3], NOW, floor=5.0) is None  # still learning


def test_days_to_limit():
    pts = [(NOW - (10 - d) * 86400, 60.0 + 2 * d) for d in range(11)]  # 80 GB now, +2 GB/day
    slope, days = st.days_to_limit(pts, 100.0)
    assert round(slope, 2) == 2.0 and days == 10.0
    flat = [(NOW - d * 86400, 50.0) for d in range(5)]
    assert st.days_to_limit(flat, 100.0)[1] is None


def test_duplicate_entities():
    states = [
        {"entity_id": "sensor.workspace_temperature", "attributes": {"unit_of_measurement": "°C"}},
        {"entity_id": "sensor.workspace_temperature_2", "attributes": {"unit_of_measurement": "°C"}},
        {"entity_id": "sensor.workspace_humidity", "attributes": {"unit_of_measurement": "%"}},
    ]
    dups = st.find_duplicate_entities(states)
    assert dups == {"sensor.workspace_temperature": ["sensor.workspace_temperature_2"],
                    "sensor.workspace_temperature_2": ["sensor.workspace_temperature"]}


def test_sensor_rows_parse_numbers_text_and_missing():
    states = [
        {"entity_id": "sensor.t", "state": "21.5", "last_changed": iso(NOW - 600), "last_updated": iso(NOW - 600),
         "last_reported": iso(NOW - 60)},
        {"entity_id": "media_player.ps5", "state": "playing", "last_changed": iso(NOW - 100), "last_updated": iso(NOW - 100)},
        {"entity_id": "sensor.dead", "state": "unavailable", "last_updated": iso(NOW - 900)},
    ]
    tracked = [TrackedSensor(entity_id=e) for e in ("sensor.t", "media_player.ps5", "sensor.dead", "sensor.gone")]
    rows = {r["entity_id"]: r for r in datahealth.sensor_rows(states, tracked, NOW)}
    assert rows["sensor.t"]["value"] == 21.5 and rows["sensor.t"]["updated_ts"] == NOW - 60
    assert rows["sensor.t"]["changed_ts"] == NOW - 600
    assert rows["media_player.ps5"]["state"] == "playing" and rows["media_player.ps5"]["value"] is None
    assert rows["sensor.dead"]["state"] == "unavailable"
    assert rows["sensor.gone"]["state"] == "missing"


def test_digest_slot_is_last_weekly_time():
    now = int(datetime(2026, 12, 9, 10, 0).timestamp())  # a Wednesday, local time
    slot = datahealth.digest_slot(now, 0, 8)
    assert slot.weekday() == 0 and slot.hour == 8 and (datetime.fromtimestamp(now).astimezone() - slot).days == 2


# ---------------------------------------------------------------------------
# With a database
# ---------------------------------------------------------------------------

def ha_states(now):
    return [
        {"entity_id": "sensor.workspace_temperature", "state": "22.4",
         "attributes": {"unit_of_measurement": "°C", "friendly_name": "Workspace Temperature"},
         "last_changed": iso(now - 3 * 3600), "last_updated": iso(now - 3 * 3600), "last_reported": iso(now - 2 * 3600)},
        {"entity_id": "sensor.workspace_humidity", "state": "unavailable",
         "attributes": {"unit_of_measurement": "%", "friendly_name": "Workspace Humidity"},
         "last_changed": iso(now - 3600), "last_updated": iso(now - 3600)},
        {"entity_id": "media_player.ps5", "state": "playing", "attributes": {"friendly_name": "PS5"},
         "last_changed": iso(now - 600), "last_updated": iso(now - 600)},
    ]


@pytest.fixture
def ha_mock(monkeypatch):
    calls = []
    state = {"now": NOW}

    def handler(request: httpx.Request):
        calls.append((request.method, request.url.path, request.content))
        if request.url.path == "/api/states":
            return httpx.Response(200, json=ha_states(state["now"]))
        return httpx.Response(200, json=[])

    monkeypatch.setattr(ha, "transport", httpx.MockTransport(handler))
    return calls


async def _setup(client_nodes=True):
    await db.save_setting("homeassistant", HomeAssistantConfig(url="http://ha.local:8123", token="t").model_dump_json())
    await datahealth.save_settings(DataHealthSettings(sensors=[
        TrackedSensor(entity_id="sensor.workspace_temperature", stale_minutes=30),
        TrackedSensor(entity_id="sensor.workspace_humidity", stale_minutes=30),
        TrackedSensor(entity_id="media_player.ps5", label="PlayStation 5"),
    ]))


async def _samples(node_id, start, end, offline=(), off=()):
    heartbeats, rows = [], []
    for ts in range(start, end, 60):
        if any(a <= ts < b for a, b in off):
            continue
        heartbeats.append(ts)
        down = any(a <= ts < b for a, b in offline)
        rows.append({"node_id": node_id, "ts": ts, "reachable": 0.0 if down else 1.0,
                     **({} if down else {"cpu_percent": 12.0, "mem_used_mb": 4000.0, "mem_total_mb": 16000.0,
                                         "disk_used_gb": 50.0, "disk_total_gb": 100.0})})
    await db.save_samples(rows, [])
    for ts in heartbeats:
        await db.save_heartbeat(ts, 1, 3)


def add_node(client):
    client.delete("/api/nodes/node-local")
    return client.post("/api/nodes", json={"name": "media box", "hostname": "10.0.0.20", "ssh_user": "homelab",
                                           "os_type": "ubuntu"}).json()


def test_evaluate_finds_gaps_stale_and_unavailable_sensors(client, ha_mock):
    node = add_node(client)

    async def run():
        await _setup()
        start = NOW - 3 * 3600
        await _samples(node["id"], start, NOW, offline=[(NOW - 3600, NOW - 2400)], off=[(NOW - 2 * 3600, NOW - 2 * 3600 + 1800)])
        assert await datahealth.collect_sensors(NOW) == 3
        return await datahealth.evaluate(NOW, AlertSettings())

    ov = asyncio.run(run())
    by_id = {s.id: s for s in ov.sources}

    sampler = by_id["homeorch:sampler"]
    assert sampler.gaps and sampler.gaps[0].cause == "homeorch_off"

    n = by_id[f"node:{node['id']}"]
    causes = {g.cause for g in n.gaps}
    assert causes == {"homeorch_off", "offline"}
    assert 0.8 < n.coverage_24h < 0.95  # 20 offline minutes of ~150 sampled
    assert n.status == "warn"

    temp = by_id["sensor:sensor.workspace_temperature"]
    assert temp.status == "fail" and temp.unit == "°C"
    assert any(i.kind == "stale" for i in temp.issues)
    hum = by_id["sensor:sensor.workspace_humidity"]
    assert any(i.kind == "unavailable" for i in hum.issues)
    ps5 = by_id["sensor:media_player.ps5"]
    assert ps5.name == "PlayStation 5" and ps5.last_state == "playing" and ps5.status == "pass"

    keys = set(datahealth.alert_conditions())
    assert {"stale:sensor.workspace_temperature", "stale:sensor.workspace_humidity"} <= keys
    assert ov.score is not None and ov.counts["fail"] >= 2


def test_stale_alert_goes_through_insights_and_respects_toggle(client, ha_mock, monkeypatch):
    add_node(client)
    sent = []

    async def fake_notify(title, message, notification_id):
        sent.append(title)
        return True

    monkeypatch.setattr(insights, "notify", fake_notify)

    async def run(cfg):
        await _setup()
        await datahealth.collect_sensors(NOW)
        await datahealth.evaluate(NOW, cfg)
        await insights.save_alert_settings(cfg)
        await insights.evaluate_alerts([], NOW)
        return await db.open_alerts()

    alerts = asyncio.run(run(AlertSettings()))
    assert {a.kind for a in alerts} == {"stale"} and len(alerts) == 2
    assert all(a.node_id == "" for a in alerts)
    alerts = asyncio.run(run(AlertSettings(stale_sensors=False)))
    assert alerts == []


def test_anomaly_opens_and_alerts_after_its_minutes(client):
    node = add_node(client)

    async def run():
        hourly = []
        for h in range(1, 28 * 24):
            ts = (NOW - h * 3600) // 3600 * 3600
            hourly.append({"node_id": node["id"], "ts": ts, "reachable": 1.0, "cpu_percent": 10.0 + (h % 3),
                           "mem_used_mb": 4000.0, "mem_total_mb": 16000.0})
        async with db.connect() as conn:
            for r in hourly:
                await conn.execute(
                    "INSERT INTO node_samples_hourly (node_id, ts, reachable, cpu_percent, mem_used_mb, mem_total_mb, samples)"
                    " VALUES (?, ?, ?, ?, ?, ?, 60)",
                    (r["node_id"], r["ts"], r["reachable"], r["cpu_percent"], r["mem_used_mb"], r["mem_total_mb"]))
            await conn.commit()
        rows = [{"node_id": node["id"], "ts": NOW - 840 + i * 60, "reachable": 1.0, "cpu_percent": 95.0,
                 "mem_used_mb": 4000.0, "mem_total_mb": 16000.0} for i in range(14)]
        await db.save_samples(rows, [])
        cfg = AlertSettings(anomaly_minutes=10)
        first = await datahealth.evaluate(NOW, cfg)
        assert "anomaly:node:%s|cpu" % node["id"] not in datahealth.alert_conditions()
        later = NOW + 900
        rows = [{**r, "ts": r["ts"] + 900} for r in rows]
        await db.save_samples(rows, [])
        second = await datahealth.evaluate(later, cfg)
        return first, second

    first, second = asyncio.run(run())
    cpu = [a for a in first.anomalies if a.metric == "cpu"]
    assert cpu and cpu[0].value == 95.0 and cpu[0].expected < 15
    assert second.anomalies[0].started == first.anomalies[0].started
    assert f"anomaly:node:{node['id']}|cpu" in datahealth.alert_conditions()


def test_disk_forecast_trend_and_alert(client):
    node = add_node(client)

    async def run():
        day0 = NOW // 86400 * 86400
        async with db.connect() as conn:
            for d in range(1, 11):
                await conn.execute(
                    "INSERT INTO node_samples_daily (node_id, ts, reachable, disk_used_gb, disk_total_gb, samples)"
                    " VALUES (?, ?, 1, ?, 100, 1440)", (node["id"], day0 - d * 86400, 80.0 - 2 * d))
            await conn.commit()
        await db.save_samples([{"node_id": node["id"], "ts": NOW - 60, "reachable": 1.0, "disk_used_gb": 80.0,
                                "disk_total_gb": 100.0}], [])
        tr = await datahealth.trends(NOW)
        await datahealth.evaluate(NOW, AlertSettings(disk_forecast_days=14))
        return tr

    tr = asyncio.run(run())
    disk = next(t for t in tr.trends if t.metric == "disk")
    assert disk.limit == 100.0 and 8 <= disk.days_to_limit <= 12
    assert f"forecast:{node['id']}" in datahealth.alert_conditions()


def test_rollups_cover_sensors_and_days(client):
    async def run():
        day = NOW // 86400 * 86400 - 86400
        await db.save_sensor_samples(
            [{"entity_id": "sensor.t", "ts": day + i * 60, "value": 20.0 + (i % 2)} for i in range(120)]
            + [{"entity_id": "media_player.ps5", "ts": day + i * 60, "state": "playing" if i < 30 else "off"} for i in range(120)]
            + [{"entity_id": "sensor.t", "ts": day + 7200 + 60, "state": "unavailable"}])
        await datahealth.housekeeping(day + 86400 + 120)
        async with db.connect() as conn:
            hourly = {(r["entity_id"], r["ts"]): dict(r) for r in await (await conn.execute(
                "SELECT * FROM sensor_samples_hourly")).fetchall()}
            daily = {r["entity_id"]: dict(r) for r in await (await conn.execute(
                "SELECT * FROM sensor_samples_daily")).fetchall()}
        return hourly, daily

    hourly, daily = asyncio.run(run())
    assert daily["sensor.t"]["samples"] == 121 and daily["sensor.t"]["good"] == 120
    assert daily["sensor.t"]["value"] == pytest.approx(20.5)
    assert daily["media_player.ps5"]["active"] == 30


def test_digest_uses_llm_and_falls_back_to_template(client, ha_mock, monkeypatch, reset_state):
    add_node(client)
    seen = {}

    def llm_handler(request: httpx.Request):
        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("authorization")
        seen["body"] = json.loads(request.content)
        if seen.get("fail"):
            return httpx.Response(500, text="boom")
        return httpx.Response(200, json={"choices": [{"message": {"content": "All quiet this week."}}]})

    monkeypatch.setattr(datahealth, "transport", httpx.MockTransport(llm_handler))

    async def run():
        await _setup()
        cfg = await datahealth.get_settings()
        cfg.llm.kind = "openai_compatible"
        cfg.llm.base_url = "https://openrouter.ai/api/v1"
        cfg.llm.model = "some/model"
        cfg.llm.api_key = "sk-secret"
        public = await datahealth.save_settings(cfg)
        assert public.has_api_key and public.llm.api_key is None
        await datahealth.collect_sensors(NOW)
        await datahealth.evaluate(NOW, AlertSettings())
        good = await datahealth.build_digest(NOW, send=True)
        seen["fail"] = True
        bad = await datahealth.build_digest(NOW, send=False)
        return good, bad

    good, bad = asyncio.run(run())
    assert seen["url"] == "https://openrouter.ai/api/v1/chat/completions"
    assert seen["auth"] == "Bearer sk-secret"
    assert any("Workspace Temperature" in f for f in seen["body"]["messages"][1]["content"].splitlines())
    assert good.summary == "All quiet this week." and good.model == "some/model" and good.sent
    assert reset_state and reset_state[0][1] == "All quiet this week."
    assert bad.model == "" and "500" in bad.llm_error and bad.summary.startswith("Your homelab's data health score")
    assert [d.id for d in asyncio.run(db.list_digests())] == [bad.id, good.id]


def test_template_digest_flags_failing_container():
    from app.models import DataHealthOverview, DataHealthTrends, QualityIssue, SourceHealth, WeekComparison
    ctr = SourceHealth(id="container:n1/sonarr", kind="container", name="sonarr", status="fail",
                       issues=[QualityIssue(kind="restarts", severity="fail", message="Restarted 9 times in the last hour")])
    ov = DataHealthOverview(score=80, counts={"pass": 3, "fail": 1}, sources=[ctr])
    tr = DataHealthTrends(comparisons=[WeekComparison(source_id=ctr.id, source_name="sonarr", metric="restarts",
                                                      label="Restarts", this_week=9, last_week=0)])
    facts = datahealth.digest_facts(ov, tr, [], None, [], None)
    assert any(f.startswith("sonarr (container) is failing") for f in facts)
    assert not any("restarted 9 times this week" in f for f in facts)
    summary = datahealth.template_summary(facts, ov.score)
    assert "Nothing needs attention" not in summary and "sonarr" in summary


def test_digest_to_phone_notify_service(client, ha_mock):
    async def run():
        await _setup()
        cfg = await datahealth.get_settings()
        cfg.digest_notify_service = "notify.mobile_app_pixel"
        await datahealth.save_settings(cfg)
        await datahealth.evaluate(NOW, AlertSettings())
        return await datahealth.build_digest(NOW, send=True)

    digest = asyncio.run(run())
    assert digest.sent
    assert any(path == "/api/services/notify/mobile_app_pixel" for _, path, _ in ha_mock)


def test_scheduled_digest_once_per_week(client, ha_mock):
    async def run():
        await _setup()
        cfg = await datahealth.get_settings()
        slot = int(datahealth.digest_slot(NOW, cfg.digest_weekday, cfg.digest_hour).timestamp())
        t = slot + 3600
        await datahealth.evaluate(t, AlertSettings())
        young = await datahealth.maybe_send_digest(t, cfg, t - 3600)  # HomeOrch only ran for an hour
        first = await datahealth.maybe_send_digest(t, cfg, t - 3 * 86400)
        again = await datahealth.maybe_send_digest(t + 60, cfg, t - 3 * 86400)
        late = await datahealth.maybe_send_digest(slot + 7 * 86400 - 3600, cfg, t - 3 * 86400)
        return slot, young, first, again, late

    slot, young, first, again, late = asyncio.run(run())
    assert young is None
    assert first is not None and first.period_end == slot and first.sent
    assert again is None
    assert late is None  # the next slot isn't due yet, and the missed one is too old to catch up


def test_api_endpoints(client, ha_mock):
    node = add_node(client)
    client.put("/api/homeassistant/config", json={"url": "http://ha.local:8123", "token": "t"})
    assert client.put("/api/datahealth/settings", json={"sensors": [{"entity_id": "Bad Id"}]}).status_code == 422
    assert client.put("/api/datahealth/settings", json={"digest_notify_service": "light.kitchen"}).status_code == 422
    res = client.put("/api/datahealth/settings", json={
        "sensors": [{"entity_id": "sensor.workspace_temperature"}, {"entity_id": "sensor.workspace_temperature",
                                                                     "stale_minutes": 15}],
        "llm": {"kind": "openai_compatible", "base_url": "https://api.openai.com/v1", "model": "gpt-x", "api_key": "k"},
    })
    assert res.status_code == 200
    body = res.json()
    assert body["has_api_key"] and body["llm"]["api_key"] is None
    assert [s["stale_minutes"] for s in body["sensors"]] == [15]
    # Saving without a key keeps it; "" removes it.
    assert client.put("/api/datahealth/settings", json={**body, "llm": {**body["llm"], "api_key": None}}).json()["has_api_key"]
    assert not client.put("/api/datahealth/settings", json={**body, "llm": {**body["llm"], "api_key": ""}}).json()["has_api_key"]

    entities = client.get("/api/datahealth/ha-entities").json()
    assert [e["entity_id"] for e in entities][:1] == ["media_player.ps5"]
    ov = client.post("/api/datahealth/refresh").json()
    assert any(s["id"] == "sensor:sensor.workspace_temperature" for s in ov["sources"])
    assert client.get("/api/datahealth/overview").status_code == 200
    assert client.get("/api/datahealth/trends").status_code == 200
    assert client.get(f"/api/datahealth/series?source=node:{node['id']}&range=7d").json()["lines"][0]["label"] == "CPU"
    assert client.get("/api/datahealth/series?source=sensor:sensor.workspace_temperature").status_code == 200
    assert client.get("/api/datahealth/series?source=backup:x").status_code == 400
    assert client.post("/api/datahealth/digests").json()["facts"]
    assert len(client.get("/api/datahealth/digests").json()) == 1

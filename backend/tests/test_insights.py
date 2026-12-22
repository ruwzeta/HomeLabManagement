import asyncio
import json

import pytest

from app.services import docker_ops
from app.services import insights
from app.services.executor import CommandResult, ExecutorError

SEP = "@@HOMEORCH@@"
CTR_SEP = "@@HOMEORCH-CTR@@"


def metrics_output(cpu_total=1000, cpu_idle=800, rx=1_000_000, tx=500_000, disk_used=250000000):
    net = ("Inter-|   Receive                                                |  Transmit\n"
           " face |bytes    packets errs drop fifo frame compressed multicast|bytes    packets errs drop fifo colls carrier compressed\n"
           f"    lo: 999999 10 0 0 0 0 0 0 999999 10 0 0 0 0 0 0\n"
           f"  eth0: {rx} 10 0 0 0 0 0 0 {tx} 10 0 0 0 0 0 0\n"
           f"veth12: 777777 10 0 0 0 0 0 0 777777 10 0 0 0 0 0 0\n")
    user = cpu_total - cpu_idle
    return SEP.join([
        "0.50 0.40 0.30 1/200 1234\n",
        "MemTotal:       32000000 kB\nMemAvailable:   16000000 kB\n",
        f"1000000000 {disk_used}\n",
        "3600.5 7000.0\n",
        "12\n",
        "2\n",
        "",
        f"cpu  {user} 0 0 {cpu_idle} 0 0 0 0 0 0\n",
        net,
    ])


def container_output(restarts=0, net="1MB / 2MB"):
    stats = json.dumps({"ID": "abc123", "Name": "jellyfin", "CPUPerc": "12.5%", "MemUsage": "512MiB / 31GiB",
                        "MemPerc": "1.6%", "NetIO": net, "BlockIO": "0B / 0B", "PIDs": "20"})
    return f"{stats}\n{CTR_SEP}\n/jellyfin {restarts}\n/crashy 0\n"


@pytest.fixture(autouse=True)
def reset_state():
    for d in (insights._prev_node, insights._prev_ctr, insights._down_since):
        d.clear()
    insights._last_rollup_hour = None
    insights._last_prune = 0.0


@pytest.fixture
def notifications(monkeypatch):
    sent = []

    async def fake_notify(title, message, notification_id):
        sent.append((title, notification_id))
        return True

    async def fake_dismiss(key):
        sent.append(("dismiss", key))

    monkeypatch.setattr(insights, "notify", fake_notify)
    monkeypatch.setattr(insights, "_dismiss", fake_dismiss)
    return sent


def add_node(client):
    return client.post("/api/nodes", json={"name": "media box", "hostname": "10.0.0.20", "ssh_user": "homelab",
                                           "os_type": "ubuntu"}).json()


def install(fake_executor, state):
    return fake_executor([
        (r"/proc/loadavg", lambda c: CommandResult(0, metrics_output(**state["metrics"]), "")),
        (r"docker stats", lambda c: CommandResult(0, container_output(**state["containers"]), "")),
    ])


def test_parse_metrics_reads_cpu_ticks_and_physical_network():
    m = docker_ops.parse_metrics("n", metrics_output(cpu_total=1000, cpu_idle=800, rx=5, tx=7))
    assert (m.cpu_ticks_total, m.cpu_ticks_idle) == (1000, 800)
    assert (m.net_rx_bytes, m.net_tx_bytes) == (5, 7)  # lo and veth are skipped


def test_parse_metrics_without_new_sections_still_works():
    m = docker_ops.parse_metrics("n", SEP.join(metrics_output().split(SEP)[:7]))
    assert m.load_1 == 0.5 and m.cpu_ticks_total is None and m.net_rx_bytes is None


@pytest.mark.parametrize("text,expected", [
    ("12.5MiB", 12.5 * 1024 ** 2), ("1.2kB", 1200), ("0B", 0), ("3GB", 3e9), ("junk", None), ("", None),
])
def test_parse_size(text, expected):
    assert docker_ops.parse_size(text) == expected


def test_parse_container_section_merges_restart_counts():
    rows = {r["name"]: r for r in insights.parse_container_section(container_output(restarts=4))}
    assert rows["jellyfin"]["mem_mb"] == 512.0 and rows["jellyfin"]["restart_count"] == 4
    assert rows["jellyfin"]["net_rx"] == 1e6
    assert rows["crashy"]["cpu_percent"] is None and rows["crashy"]["restart_count"] == 0


def test_samples_become_rates_history_and_rollups(client, fake_executor, notifications):
    node = add_node(client)
    state = {"metrics": {}, "containers": {}}
    install(fake_executor, state)
    t0 = 1_800_000_000 // 3600 * 3600
    asyncio.run(insights.tick(t0 + 10))
    state["metrics"] = {"cpu_total": 2000, "cpu_idle": 1300, "rx": 1_600_000, "tx": 560_000}
    state["containers"] = {"net": "4MB / 2.6MB"}
    asyncio.run(insights.tick(t0 + 70))

    import time
    real_time = time.time
    try:
        time.time = lambda: t0 + 120
        series = client.get(f"/api/insights/nodes/{node['id']}/metrics?range=1h").json()
        containers = client.get(f"/api/insights/nodes/{node['id']}/containers?range=1h").json()
    finally:
        time.time = real_time

    assert series["bucket_seconds"] == 60
    first, second = series["points"]
    assert first["cpu_percent"] is None and first["reachable"] == 1
    assert second["cpu_percent"] == 50.0  # 1000 ticks, 500 idle
    assert second["net_rx_bps"] == 10000.0 and second["net_tx_bps"] == 1000.0
    assert second["mem_used_mb"] == 15625.0
    jelly = next(c for c in containers if c["name"] == "jellyfin")
    assert jelly["avg_cpu_percent"] == 12.5 and jelly["points"][1]["net_rx_bps"] == 50000.0

    # The next hour rolls the first one up into the hourly table.
    asyncio.run(insights.tick(t0 + 3600 + 5))
    from app import database as db
    rows = asyncio.run(db.node_series(node["id"], t0, 3600, True))
    assert rows and rows[0]["ts"] == t0 and rows[0]["cpu_percent"] == 50.0


def test_offline_alert_opens_after_threshold_and_resolves(client, fake_executor, monkeypatch, notifications):
    node = add_node(client)
    client.put("/api/insights/alert-settings", json={"offline_minutes": 5})
    client.delete("/api/nodes/node-local")
    fake = fake_executor([])

    def broken(c):
        raise ExecutorError("Connection refused")

    fake.rules = [(r"/proc/loadavg", broken)]
    t = 1_800_000_000
    asyncio.run(insights.tick(t))
    assert client.get("/api/insights/alerts").json() == []
    asyncio.run(insights.tick(t + 360))
    alerts = client.get("/api/insights/alerts").json()
    assert len(alerts) == 1 and alerts[0]["kind"] == "offline" and alerts[0]["resolved_at"] is None
    assert alerts[0]["notified"] and notifications[0][1] == f"homeorch_alert_offline_{node['id'].replace('-', '_')}"

    # Still down: no second notification.
    asyncio.run(insights.tick(t + 420))
    assert len(notifications) == 1

    fake.rules = [(r"/proc/loadavg", CommandResult(0, metrics_output(), ""))]
    asyncio.run(insights.tick(t + 480))
    alerts = client.get("/api/insights/alerts").json()
    assert alerts[0]["resolved_at"] is not None
    assert notifications[-1] == ("dismiss", f"offline:{node['id']}")


def test_disk_and_restart_loop_alerts(client, fake_executor, notifications):
    node = add_node(client)
    state = {"metrics": {"disk_used": 950000000}, "containers": {"restarts": 1}}
    install(fake_executor, state)
    t = 1_800_000_000
    asyncio.run(insights.tick(t))
    state["containers"] = {"restarts": 5}
    asyncio.run(insights.tick(t + 60))
    # The fake answers for "This host" too, so pick this node's alerts.
    kinds = {a["kind"]: a for a in client.get("/api/insights/alerts").json() if a["node_id"] == node["id"]}
    assert set(kinds) == {"disk", "restarts"}
    assert "95%" in kinds["disk"]["title"]
    assert kinds["restarts"]["key"] == f"restarts:{node['id']}:jellyfin"

    # Turning alerts off closes the open ones.
    client.put("/api/insights/alert-settings", json={"enabled": False})
    asyncio.run(insights.tick(t + 120))
    assert all(a["resolved_at"] for a in client.get("/api/insights/alerts").json())


def test_alert_settings_validation(client):
    assert client.get("/api/insights/alert-settings").json()["disk_percent"] == 90
    assert client.put("/api/insights/alert-settings", json={"disk_percent": 10}).status_code == 422


def test_summary_counts_activity_and_uptime(client, fake_executor):
    import time

    from app import database as db
    from app.models import DeploymentLog

    node = add_node(client)
    install(fake_executor, {"metrics": {}, "containers": {}})
    asyncio.run(insights.tick(time.time() - 60))
    asyncio.run(db.save_deployment_log(DeploymentLog(id="d1", node_id=node["id"], created_at=db.now_iso(),
                                                     status="success", log_output="")))
    asyncio.run(db.save_deployment_log(DeploymentLog(id="d2", node_id=node["id"], created_at=db.now_iso(),
                                                     status="error", log_output="")))
    summary = client.get("/api/insights/summary?days=7").json()
    assert summary["deploys"] == {"total": 2, "failed": 1, "avg_minutes": None}
    assert len(summary["daily"]) in (7, 8) and summary["daily"][-1]["deploys"] == 2
    mine = next(n for n in summary["nodes"] if n["node_id"] == node["id"])
    assert mine["online"] is True and mine["uptime_percent"] == 100.0 and mine["disk_percent"] == 25.0


def test_unknown_node_is_404(client):
    assert client.get("/api/insights/nodes/nope/metrics").status_code == 404


def test_count_restarts_ignores_recreated_containers():
    from app.database import count_restarts
    assert count_restarts([10, 0, 0, 1]) == 1
    assert count_restarts([2, None, 5, 5]) == 3
    assert count_restarts([]) == 0


def test_uptime_weighs_rolled_up_hours_by_their_samples(client, fake_executor):
    from app import database as db

    client.delete("/api/nodes/node-local")
    node = add_node(client)
    hour = 1_800_000_000 // 3600 * 3600
    # A full hour offline (rolled up), then 30 minutes online not yet rolled up.
    down = [{"node_id": node["id"], "ts": hour + 60 * i, "reachable": 0.0} for i in range(60)]
    up = [{"node_id": node["id"], "ts": hour + 3600 + 60 * i, "reachable": 1.0, "cpu_percent": 20.0} for i in range(30)]
    asyncio.run(db.save_samples(down + up, []))
    asyncio.run(db.roll_up_hours(hour, hour + 3600))
    stats = asyncio.run(db.node_overview(hour))[node["id"]]
    assert round(stats["uptime"], 3) == round(30 / 90, 3)
    assert stats["avg_cpu"] == 20.0


def test_rollup_backfills_hours_left_while_stopped(client):
    from app import database as db

    client.delete("/api/nodes/node-local")
    node = add_node(client)
    hour = 1_800_000_000 // 3600 * 3600
    samples = [{"node_id": node["id"], "ts": hour + 60 * i, "reachable": 1.0,
                "cpu_percent": 100.0 if i == 0 else 0.0} for i in range(30)]
    asyncio.run(db.save_samples(samples, []))
    asyncio.run(insights.housekeeping(hour + 1800))  # rolls up the (unfinished) previous hours only
    # HomeOrch was off for 5 hours; the half hour sampled before it stopped must still be rolled up.
    asyncio.run(insights.housekeeping(hour + 6 * 3600 + 10))
    rows = asyncio.run(db.node_series(node["id"], hour, 3600, True))
    assert [r["ts"] for r in rows] == [hour]
    stats = asyncio.run(db.node_overview(hour))[node["id"]]
    assert stats["peak_cpu"] == 100.0  # the hourly maximum, not the hour's average


def test_failed_metrics_command_counts_as_unreachable(client, fake_executor):
    node = add_node(client)
    fake_executor([(r"/proc/loadavg", CommandResult(-1, "", "Command timed out"))])
    from app import database as db
    sample = insights.sample_node(asyncio.run(db.get_node_by_id(node["id"])))
    assert sample.metrics.reachable is False and "timed out" in sample.metrics.error


def test_container_restarts_counted_before_bucketing_and_kept_in_rollups(client):
    from app import database as db

    node = add_node(client)
    hour = 1_800_000_000 // 3600 * 3600
    rows = [{"node_id": node["id"], "name": name, "ts": hour + t, "restart_count": c}
            for name, series in {"web": [(0, 0), (60, 5), (300, 5)], "db": [(0, 10), (60, 0), (120, 1)],
                                   "gap": [(0, 0), (60, None), (120, 5)]}.items()
            for t, c in series]
    asyncio.run(db.save_samples([], rows))
    by_name = {s.name: s for s in asyncio.run(insights.container_history(node["id"], "24h", now=hour + 600))}
    assert by_name["web"].restarts == 5  # the rise sits inside the first 5-minute bucket
    assert by_name["db"].restarts == 1  # recreated (10 -> 0), then one restart
    assert by_name["gap"].restarts == 5  # a sample without a count is skipped, not compared with

    asyncio.run(db.roll_up_hours(hour, hour + 3600))
    by_name = {s.name: s for s in asyncio.run(insights.container_history(node["id"], "7d", now=hour + 7200))}
    assert by_name["web"].restarts == 5 and by_name["db"].restarts == 1 and by_name["gap"].restarts == 5

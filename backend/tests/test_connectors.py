import asyncio
import base64
import json
import time
from types import SimpleNamespace

import httpx
import pytest
import yaml

from app.models import AlertSettings, BackupSource
from app.services import compose_import, connectors
from app.services import executor as ex
from app.services.executor import CommandResult

CONFIG_XML = "<Config>\n  <Port>7878</Port>\n  <ApiKey>0123456789abcdef0123456789abcdef</ApiKey>\n</Config>\n"


def ps_row(name, state="running", image="img", project=None, ports="", labels=""):
    if project:
        labels = f"com.docker.compose.project={project},com.docker.compose.service={name}" + (f",{labels}" if labels else "")
    return json.dumps({"ID": name[:12], "Names": name, "Image": image, "State": state, "Status": state,
                       "Ports": ports, "CreatedAt": "", "Labels": labels})


def ps(*rows):
    return CommandResult(0, "\n".join(rows) + "\n", "")


@pytest.fixture(autouse=True)
def clean_state():
    for store in (connectors._state, connectors._since_ts, connectors._meta, connectors._keys):
        store.clear()
    yield


@pytest.fixture
def api(monkeypatch):
    """Fake service APIs on 10.0.0.5. Returns the requests received."""
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        port, path = request.url.port or 80, request.url.path
        if port == 8096:
            if path == "/health":
                return httpx.Response(200, text="Healthy")
            if request.headers.get("authorization") != 'MediaBrowser Token="jfkey"':
                return httpx.Response(401)
            if path == "/Items/Counts":
                return httpx.Response(200, json={"MovieCount": 12, "SeriesCount": 3, "EpisodeCount": 40})
            if path == "/Sessions":
                return httpx.Response(200, json=[{"Id": "a"}, {"Id": "b"}])
            if path == "/Library/Refresh":
                return httpx.Response(204)
        if port == 7878:
            if path == "/ping":
                return httpx.Response(200, json={"status": "OK"})
            if request.headers.get("x-api-key") != "0123456789abcdef0123456789abcdef":
                return httpx.Response(401)
            if path == "/api/v3/movie":
                return httpx.Response(200, json=[{"id": 1}, {"id": 2}, {"id": 3}])
            if path in ("/api/v3/wanted/missing", "/api/v3/queue"):
                return httpx.Response(200, json={"totalRecords": 7 if "missing" in path else 2, "records": []})
            if path == "/api/v3/health":
                return httpx.Response(200, json=[])
            if path == "/api/v3/command":
                return httpx.Response(201, json={"id": 9})
        if port == 80 and request.url.host == "10.0.0.5":
            if request.headers.get("authorization") != "Basic " + base64.b64encode(b"admin:pw").decode():
                return httpx.Response(401)
            return httpx.Response(200, json={"num_dns_queries": 1200, "num_blocked_filtering": 300,
                                             "avg_processing_time": 0.0123})
        if request.url.host == "ha.local":
            if request.headers.get("authorization") != "Bearer hatoken":
                return httpx.Response(401)
            if path == "/api/":
                return httpx.Response(200, json={"message": "API running."})
            if path == "/api/states":
                return httpx.Response(200, json=[
                    {"entity_id": "update.core", "state": "on"}, {"entity_id": "update.os", "state": "off"},
                    {"entity_id": "light.den", "state": "unavailable"}, {"entity_id": "sensor.t", "state": "21"}])
        return httpx.Response(503)

    monkeypatch.setattr(connectors, "transport", httpx.MockTransport(handler))
    return seen


def _place(client, node_id, *service_ids):
    for sid in service_ids:
        assert client.post("/api/services/allocations", json={"service_id": sid, "node_id": node_id}).status_code == 200


@pytest.fixture
def nas(client):
    node = client.post("/api/nodes", json={"name": "NAS", "hostname": "10.0.0.5"}).json()
    _place(client, node["id"], "jellyfin", "radarr", "prowlarr", "postgresql")
    return node


def test_hub_lists_placed_services_with_their_connector(client, nas):
    items = {i["id"]: i for i in client.get("/api/connectors").json()["items"]}
    assert set(items) == {"jellyfin", "radarr", "prowlarr", "postgresql"}
    jf = items["jellyfin"]
    assert jf["web_url"] == "http://10.0.0.5:8096/" and jf["check"] == "HTTP /health on port 8096"
    assert jf["widgets"] == ["Movies", "Series", "Episodes", "Active sessions"]
    assert jf["credential"] == "missing" and "Media tab" in jf["credential_help"]
    assert jf["backup"]["paths"] == ["/opt/homelab/jellyfin/config"] and jf["backup"]["covered_by"] == []
    assert items["postgresql"]["web_url"] is None and items["postgresql"]["check"] == "TCP port 5432"
    assert items["postgresql"]["backup"]["stop"] is True
    assert items["radarr"]["credential"] == "ok"  # read from config.xml when first needed
    assert all(i["health"]["status"] == "unknown" for i in items.values())


def test_health_checks_follow_container_state_then_the_api(client, nas, api, fake_executor):
    fake_executor([(r"^docker ps -a", ps(ps_row("jellyfin"), ps_row("radarr", "exited")))])
    asyncio.run(connectors.check_all())
    items = {i["id"]: i for i in client.get("/api/connectors").json()["items"]}
    assert items["jellyfin"]["health"]["status"] == "up" and items["jellyfin"]["health"]["detail"] == "HTTP 200 on /health"
    assert items["radarr"]["health"]["status"] == "stopped" and "exited" in items["radarr"]["health"]["detail"]
    assert items["prowlarr"]["health"]["status"] == "missing" and "isn't deployed yet" in items["prowlarr"]["health"]["detail"]
    assert items["jellyfin"]["uptime_24h"] == 100.0 and items["radarr"]["uptime_24h"] == 0.0
    assert items["prowlarr"]["uptime_24h"] is None  # missing containers aren't counted
    # Problems first.
    assert [i["id"] for i in client.get("/api/connectors").json()["items"]][0] == "radarr"


def test_unreachable_node_is_unknown_not_down(client, nas, api, monkeypatch):
    def boom(node, timeout=None):
        raise ex.ExecutorError("ssh: connect timed out")
    monkeypatch.setattr(ex, "get_executor", boom)
    health = asyncio.run(connectors.check_all())
    assert health["jellyfin"].status == "unknown" and "Can't list containers" in health["jellyfin"].detail


def test_http_check_failure_is_down(client, nas, api, fake_executor, monkeypatch):
    fake_executor([(r"^docker ps -a", ps(ps_row("prowlarr")))])
    health = asyncio.run(connectors.check_all())  # the fake API answers 503 on 9696
    assert health["prowlarr"].status == "down" and health["prowlarr"].detail == "HTTP 503 on /ping"


def test_widgets_read_the_arr_key_from_its_config_file(client, nas, api, fake_executor):
    fake = fake_executor([(r"^cat /opt/homelab/radarr/config/config.xml$", CommandResult(0, CONFIG_XML, ""))])
    stats = {w["label"]: w for w in client.get("/api/connectors/radarr/widgets").json()}
    assert stats["Movies"]["value"] == 3 and stats["Missing"]["text"] == "7" and stats["Queue"]["value"] == 2
    assert stats["Health issues"]["value"] == 0
    client.get("/api/connectors/radarr/widgets")
    assert sum(c.startswith("cat ") for c in fake.commands) == 1  # cached


def test_widgets_use_the_media_tab_key(client, nas, api):
    res = client.get("/api/connectors/jellyfin/widgets").json()
    assert all("Media tab" in w["error"] for w in res)
    assert client.put("/api/media/config", json={"jellyfin_api_key": "jfkey"}).status_code == 200
    stats = {w["label"]: w["value"] for w in client.get("/api/connectors/jellyfin/widgets").json()}
    assert stats == {"Movies": 12, "Series": 3, "Episodes": 40, "Active sessions": 2}
    assert client.get("/api/connectors").json()["items"][0]["credential"] == "ok"


def test_pasted_key_is_write_only_and_sent_as_basic_auth(client, api):
    node = client.post("/api/nodes", json={"name": "Pi", "hostname": "10.0.0.5"}).json()
    _place(client, node["id"], "adguardhome")
    item = client.get("/api/connectors").json()["items"][0]
    assert item["credential"] == "missing" and item["credential_kind"] == "paste"
    assert client.put("/api/connectors/jellyfin/credential", json={"value": "x"}).status_code == 404
    assert client.put("/api/connectors/adguardhome/credential", json={"value": "admin:pw"}).json() == {"message": "Saved."}
    assert "admin:pw" not in client.get("/api/connectors").text
    stats = {w["label"]: w for w in client.get("/api/connectors/adguardhome/widgets").json()}
    assert stats["DNS queries"]["text"] == "1,200" and stats["Blocked"]["value"] == 300
    assert stats["Avg reply (s)"]["text"] == "0.01"


def test_rejected_key_is_not_a_homeorch_401(client, nas, api):
    client.put("/api/media/config", json={"jellyfin_api_key": "wrong"})
    res = client.post("/api/connectors/jellyfin/actions/scan")
    assert res.status_code == 502 and "refused the key" in res.json()["detail"]


def test_actions_call_the_api_and_restart_uses_docker(client, nas, api, fake_executor):
    fake = fake_executor([(r"^cat .*config.xml$", CommandResult(0, CONFIG_XML, ""))])
    res = client.post("/api/connectors/radarr/actions/search-missing").json()
    assert "accepted it (HTTP 201)" in res["message"]
    command = [r for r in api if r.url.path == "/api/v3/command"][0]
    assert command.method == "POST" and json.loads(command.content) == {"name": "MissingMoviesSearch"}
    assert client.post("/api/connectors/radarr/actions/restart").json() == {"message": "Restarted Radarr."}
    assert "docker restart radarr" in fake.commands
    assert client.post("/api/connectors/radarr/actions/nope").status_code == 404
    assert client.get("/api/connectors/unknown/widgets").status_code == 404


def test_home_assistant_joins_once_configured(client, api):
    client.put("/api/homeassistant/config", json={"url": "http://ha.local", "token": "hatoken"})
    health = asyncio.run(connectors.check_all())
    assert health["home-assistant"].status == "up"
    item = client.get("/api/connectors").json()["items"][0]
    assert item["kind"] == "external" and item["web_url"] == "http://ha.local" and item["can_restart"] is False
    stats = {w["label"]: w["value"] for w in client.get("/api/connectors/home-assistant/widgets").json()}
    assert stats == {"Entities": 4, "Updates": 1, "Unavailable": 1}
    assert client.post("/api/connectors/home-assistant/actions/restart").status_code == 400


def test_extract_and_format():
    data = {"a": {"b": [{"x": 1}, {"x": "2.5"}]}, "flag": True}
    assert connectors.extract(data, "a.b#") == 2
    assert connectors.extract(data, "a.b.1.x") == 2.5
    assert connectors.extract(data, "flag") == 1
    assert connectors.extract([{"s": "on", "id": "update.a"}, {"s": "on", "id": "light.b"}], "", {"id": "update.*", "s": "on"}) == 1
    for field in ("a.c", "a.b.5", "a"):
        with pytest.raises(ValueError):
            connectors.extract(data, field)
    assert connectors.format_value(1234567, "count") == "1,234,567"
    assert connectors.format_value(3 * 1024 ** 3, "bytes") == "3.0 GB"
    assert connectors.format_value(42.4, "percent") == "42%"


def test_down_services_raise_an_alert_after_the_grace_period(client, nas, api, fake_executor):
    fake_executor([(r"^docker ps -a", ps(ps_row("jellyfin", "exited")))])
    asyncio.run(connectors.check_all())
    cfg = AlertSettings(service_down_minutes=5)
    now = time.time()
    assert connectors.alert_conditions(cfg, now) == {}
    found = connectors.alert_conditions(cfg, now + 301)
    kind, node_id, title, message = found["service:jellyfin"]
    assert kind == "service" and node_id == nas["id"] and title == "Jellyfin is down on NAS" and "exited" in message
    assert "service:prowlarr" not in found  # never deployed: not an outage
    assert connectors.alert_conditions(AlertSettings(service_down=False), now + 301) == {}


def test_backup_coverage_counts_jobs_holding_the_folders(client, nas):
    t = asyncio.run(connectors.target("radarr"))
    coverage = connectors.backup_paths(t)
    assert coverage.paths == ["/opt/homelab/radarr/config"] and coverage.stop is False
    job = SimpleNamespace(name="Configs", node_id=nas["id"], sources=[BackupSource(kind="path", value="./")])
    other = SimpleNamespace(name="Elsewhere", node_id="x", sources=[BackupSource(kind="path", value="/")])
    narrow = SimpleNamespace(name="Media", node_id=nas["id"], sources=[BackupSource(kind="path", value="/media")])
    assert connectors.covering_jobs(t, coverage, [job, other, narrow]) == ["Configs"]
    # Models and caches aren't worth a backup.
    _place(client, nas["id"], "ollama")
    assert connectors.backup_paths(asyncio.run(connectors.target("ollama"))) is None


# ---------------------------------------------------------------------------
# Adopting containers
# ---------------------------------------------------------------------------

INSPECT = [{
    "Name": "/my-jelly",
    "Config": {"Image": "jellyfin/jellyfin:10.10.7", "Env": ["PATH=/usr/bin", "TZ=Europe/Paris", "JELLYFIN_DATA=/x"]},
    "HostConfig": {"PortBindings": {"8096/tcp": [{"HostIp": "", "HostPort": "18096"}, {"HostIp": "::", "HostPort": "18096"}],
                                    "1900/udp": None}},
    "Mounts": [{"Type": "bind", "Source": "/srv/jelly/config", "Destination": "/config", "RW": True},
               {"Type": "volume", "Name": "jelly_cache", "Destination": "/cache", "RW": True},
               {"Type": "bind", "Source": "/mnt/movies", "Destination": "/data/movies", "RW": False}],
}]


@pytest.fixture
def box(client, fake_executor):
    node = client.post("/api/nodes", json={"name": "Box", "hostname": "10.0.0.7"}).json()
    rows = ps(ps_row("my-jelly", image="jellyfin/jellyfin:10.10.7"),
              ps_row("grafana", image="grafana/grafana:11"),
              ps_row("ollama", image="ollama/ollama", project="homelab"),       # HomeOrch's own stack
              ps_row("homeorch-job-1", image="ultralytics", labels="homeorch.job=1"),
              ps_row("homeorch", image="homeorch:latest"))
    inspect_rules = [
        (r"^docker inspect --type container my-jelly$", CommandResult(0, json.dumps(INSPECT), "")),
        (r"^docker inspect --type container grafana$", CommandResult(0, json.dumps([{
            "Config": {"Image": "grafana/grafana:11", "Env": ["PATH=/usr/bin", "GF_PATHS_DATA=/var/lib/grafana",
                                                              "GF_SECURITY_ADMIN_USER=me"]},
            "HostConfig": {"PortBindings": {"3000/tcp": [{"HostPort": "3300"}]}},
            "Mounts": [{"Type": "volume", "Name": "grafana-data", "Destination": "/var/lib/grafana", "RW": True}]}]), "")),
        (r"^docker image inspect", lambda c: CommandResult(0, json.dumps(
            ["PATH=/usr/bin", "GF_PATHS_DATA=/var/lib/grafana"] if "grafana" in c else ["PATH=/usr/bin"]), "")),
        (r"^docker ps", rows),
    ]
    fake_executor(inspect_rules)
    return node


def test_unmanaged_lists_foreign_containers_with_their_match(client, box):
    data = client.get("/api/connectors/unmanaged").json()
    found = {c["name"]: c for c in data["containers"]}
    assert set(found) == {"my-jelly", "grafana"} and data["unreachable"] == []
    assert found["my-jelly"]["match_id"] == "jellyfin" and found["my-jelly"]["match_taken"] is None
    assert found["grafana"]["match_id"] is None


def test_adopt_as_a_catalog_service_keeps_its_ports_and_folders(client, box):
    res = client.post("/api/connectors/adopt", json={"node_id": box["id"], "container": "my-jelly", "service_id": "jellyfin"})
    assert res.status_code == 200 and res.json()["service_id"] == "jellyfin"
    alloc = next(a for a in client.get("/api/services/allocations").json() if a["service_id"] == "jellyfin")
    assert alloc["managed"] is False and alloc["container_name"] == "my-jelly"
    assert alloc["port_overrides"] == {"8096": 18096}
    assert alloc["volume_overrides"] == {"/config": "/srv/jelly/config", "/cache": "jelly_cache",
                                         "/data/movies": "/mnt/movies"}
    # Never deployed by HomeOrch, and not offered again.
    assert "jellyfin" not in client.get(f"/api/deploy/preview/{box['id']}").json()["compose_yaml"]
    left = client.get("/api/connectors/unmanaged").json()["containers"]
    assert "my-jelly" not in {c["name"] for c in left if c["node_id"] == box["id"]}
    item = client.get("/api/connectors").json()["items"][0]
    assert item["adopted"] and item["container"] == "my-jelly" and item["web_url"] == "http://10.0.0.7:18096/"
    assert item["backup"]["paths"] == ["/srv/jelly/config"] and item["backup"]["volumes"] == []  # the cache is left out
    # Adopting a second Jellyfin is refused.
    again = client.post("/api/connectors/adopt", json={"node_id": box["id"], "container": "my-jelly", "service_id": "jellyfin"})
    assert again.status_code == 409

    assert "keeps running" in client.post("/api/connectors/jellyfin/release").json()["message"]
    alloc = next(a for a in client.get("/api/services/allocations").json() if a["service_id"] == "jellyfin")
    assert alloc["managed"] is True and alloc["enabled"] is False and alloc["node_id"] is None
    assert client.post("/api/connectors/jellyfin/release").status_code == 400


def test_adopt_as_a_custom_service(client, box):
    res = client.post("/api/connectors/adopt", json={"node_id": box["id"], "container": "grafana"})
    assert res.status_code == 200 and res.json()["service_id"] == "grafana"
    svc = next(s for s in client.get("/api/services").json() if s["id"] == "grafana")
    assert svc["image"] == "grafana/grafana:11" and svc["builtin"] is False and svc["category"] == "custom"
    assert svc["default_ports"] == [{"host": 3300, "container": 3000, "protocol": "tcp"}]
    assert svc["env_variables"] == {"GF_SECURITY_ADMIN_USER": "me"}  # the image's own variables left out
    assert svc["storage_requirements"][0]["host_path"] == "grafana-data"
    item = next(i for i in client.get("/api/connectors").json()["items"] if i["id"] == "grafana")
    assert item["web_url"] == "http://10.0.0.7:3300/" and item["check"] == "HTTP / on port 3300"
    assert item["backup"] == {"paths": [], "covered_by": [], "stop": False, "volumes": ["grafana-data"]}
    dup = client.post("/api/connectors/adopt", json={"node_id": box["id"], "container": "grafana"})
    assert dup.status_code == 409 and "Pick another id" in dup.json()["detail"]
    assert client.post("/api/connectors/adopt", json={"node_id": box["id"], "container": "grafana",
                                                      "new_id": "grafana2"}).status_code == 200


def test_adopted_services_are_reached_by_published_port_even_from_neighbours(client, box):
    client.post("/api/connectors/adopt", json={"node_id": box["id"], "container": "my-jelly", "service_id": "jellyfin"})
    _place(client, box["id"], "jellyseerr")
    compose = yaml.safe_load(client.get(f"/api/deploy/preview/{box['id']}").json()["compose_yaml"])
    assert "JELLYFIN_HOST=http://10.0.0.7:18096" in compose["services"]["jellyseerr"]["environment"]
    assert "jellyfin" not in compose["services"]


# ---------------------------------------------------------------------------
# Importing a compose file
# ---------------------------------------------------------------------------

COMPOSE = """
services:
  immich-server:
    image: ghcr.io/immich-app/immich-server:${IMMICH_VERSION:-release}
    ports: ["2283:2283", "127.0.0.1:9090:9090/udp", "8000-8010:8000-8010"]
    volumes:
      - ${UPLOAD_LOCATION:-./library}:/usr/src/app/upload
      - /etc/localtime:/etc/localtime:ro
      - model-cache:/cache
    environment:
      DB_PASSWORD: ${DB_PASSWORD}
      TZ: Europe/Paris
    env_file: .env
    depends_on: [database]
    deploy:
      resources:
        reservations:
          devices: [{driver: nvidia, count: 1, capabilities: [gpu]}]
        limits: {memory: 4g}
  database:
    image: postgres:16
    command: postgres -c shared_buffers=512MB
    environment: ["POSTGRES_PASSWORD=$${literal}"]
    volumes: [{type: bind, source: ./pg, target: /var/lib/postgresql/data}]
  vpn-app:
    image: alpine
    network_mode: service:database
  builder:
    build: .
volumes:
  model-cache:
"""


def test_compose_import_drafts_templates(client):
    res = client.post("/api/services/import-compose", json={"yaml": COMPOSE}).json()
    t = {x["id"]: x for x in res["templates"]}
    assert set(t) == {"immich-server", "database", "vpn-app"} and res["conflicts"] == []
    im = t["immich-server"]
    assert im["image"] == "ghcr.io/immich-app/immich-server:release" and im["name"] == "Immich Server"
    assert im["default_ports"] == [{"host": 2283, "container": 2283, "protocol": "tcp"},
                                   {"host": 9090, "container": 9090, "protocol": "udp"}]
    assert [v["host_path"] for v in im["storage_requirements"]] == ["./library", "/etc/localtime", "./immich-server/model-cache"]
    assert im["storage_requirements"][1]["mode"] == "ro"
    assert im["env_variables"] == {"DB_PASSWORD": "", "TZ": "Europe/Paris"}
    assert im["requires_gpu"] and im["preferred_gpu_type"] == "nvidia" and im["min_ram_mb"] == 4096
    assert im["dependencies"] == ["database"] and im["builtin"] is False
    db_ = t["database"]
    assert db_["command"] == ["postgres", "-c", "shared_buffers=512MB"]
    assert db_["env_variables"] == {"POSTGRES_PASSWORD": "${literal}"}
    assert db_["storage_requirements"] == [{"host_path": "./pg", "container_path": "/var/lib/postgresql/data", "mode": "rw"}]
    assert t["vpn-app"]["network_via"] == "database"
    text = " ".join(res["warnings"])
    for bit in ("port range", "model-cache", "env_file", "DB_PASSWORD", "builder: skipped"):
        assert bit in text
    # Saving goes through the normal custom-service route.
    assert client.post("/api/services/custom", json=im).status_code == 200
    again = client.post("/api/services/import-compose", json={"yaml": COMPOSE}).json()
    assert again["conflicts"] == ["immich-server"]


def test_compose_import_errors(client):
    assert "valid YAML" in client.post("/api/services/import-compose", json={"yaml": "a: [b"}).json()["detail"]
    assert "No services" in client.post("/api/services/import-compose", json={"yaml": "version: '3'"}).json()["detail"]
    assert client.post("/api/services/import-compose", json={}).status_code == 400
    assert "https" in client.post("/api/services/import-compose", json={"url": "http://x/y.yml"}).json()["detail"]


def test_compose_import_from_a_link(client, monkeypatch):
    asked = []

    def handler(request):
        asked.append(str(request.url))
        return httpx.Response(200, text="services:\n  web:\n    image: nginx\n    ports: ['8080:80']\n")
    monkeypatch.setattr(compose_import, "transport", httpx.MockTransport(handler))
    res = client.post("/api/services/import-compose",
                      json={"url": "https://github.com/me/stack/blob/main/compose.yml"}).json()
    assert res["templates"][0]["image"] == "nginx"
    assert asked == ["https://raw.githubusercontent.com/me/stack/main/compose.yml"]


def test_compose_import_refuses_private_addresses(client):
    res = client.post("/api/services/import-compose", json={"url": "https://localhost/compose.yml"})
    assert res.status_code == 400 and "isn't a public address" in res.json()["detail"]

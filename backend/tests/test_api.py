import json

import pytest

from app.config import settings
from app.services.executor import CommandResult
from app.main import frontend_dist


def test_health(client):
    res = client.get("/api/health")
    assert res.status_code == 200
    data = res.json()
    assert data["status"] == "healthy"
    assert data["auth_required"] is False


def test_fresh_install_registers_local_node_only(client):
    nodes = client.get("/api/nodes").json()
    assert len(nodes) == 1
    assert nodes[0]["connection_type"] == "local"
    assert nodes[0]["id"] == "node-local"


def test_demo_seed_fleet(demo_client):
    nodes = demo_client.get("/api/nodes").json()
    assert len(nodes) == 4
    assert {"ubuntu", "pop_os", "windows_wsl"} <= {n["os_type"] for n in nodes}


def test_services_catalog(client):
    catalog = client.get("/api/services").json()
    ids = {s["id"] for s in catalog}
    for expected in ("jellyfin", "radarr", "sonarr", "jellyseerr", "searxng", "lightrag", "postgresql",
                     "portainer-server", "portainer-agent", "ollama", "open-webui", "vllm", "jupyterlab",
                     "mlflow", "qdrant"):
        assert expected in ids
    lightrag = next(s for s in catalog if s["id"] == "lightrag")
    assert lightrag["image"] != "python:3.11-slim"


def test_allocations_cover_whole_catalog(client):
    catalog = client.get("/api/services").json()
    allocs = client.get("/api/services/allocations").json()
    assert {a["service_id"] for a in allocs} == {s["id"] for s in catalog}
    # Nothing is placed on a fresh install.
    assert all(not a["enabled"] and a["node_id"] is None for a in allocs)


def test_allocation_rejects_unknown_node(client):
    res = client.post("/api/services/allocations", json={"service_id": "ollama", "node_id": "nope"})
    assert res.status_code == 404


def test_password_never_returned_and_preserved_on_update(client):
    created = client.post("/api/nodes", json={
        "name": "gpu box", "hostname": "10.0.0.5", "ssh_auth_type": "password", "ssh_password": "hunter2",
    }).json()
    assert created["ssh_password"] is None
    assert created["has_ssh_password"] is True

    payload = {**created, "name": "gpu box renamed", "ssh_password": ""}
    updated = client.put(f"/api/nodes/{created['id']}", json=payload).json()
    assert updated["name"] == "gpu box renamed"
    assert updated["has_ssh_password"] is True


def test_planner_validation(demo_client):
    val = demo_client.get("/api/planner/validate").json()
    assert "is_valid" in val
    assert len(val["node_usage"]) == 4


def test_auto_optimize_and_apply(demo_client_without_history):
    result = demo_client_without_history.post("/api/planner/auto-optimize?live=false").json()
    recs = result["recommendations"]
    by_service = {r["service_id"]: r for r in recs}
    assert by_service["ollama"]["recommended_node_id"] == "node-popos"
    assert by_service["ollama"]["action"] == "place"
    assert by_service["ollama"]["factors"]
    assert len(result["nodes"]) == 4
    assert any("No Insights metrics" in n for n in result["notes"])
    res = demo_client_without_history.post("/api/planner/apply-recommendations", json=recs)
    assert res.status_code == 200


def test_auto_optimize_keeps_what_already_runs(demo_client_without_history, fake_executor):
    from app.services import executor as ex
    ps = (
        '{"ID":"abc","Names":"ollama","Image":"ollama/ollama:latest","State":"running","Status":"Up 2 days",'
        '"Ports":"0.0.0.0:11434->11434/tcp","Labels":"com.docker.compose.project=homelab,'
        'com.docker.compose.service=ollama"}\n'
        '{"ID":"def","Names":"adguard","Image":"adguard/adguardhome","State":"running","Status":"Up",'
        '"Ports":"0.0.0.0:3080->3000/tcp","Labels":""}\n'
    )
    fake_executor([(r"docker ps", ex.CommandResult(0, ps, ""))])
    result = demo_client_without_history.post("/api/planner/auto-optimize").json()
    by_service = {r["service_id"]: r for r in result["recommendations"]}
    # The fake answers for every node, so ollama runs "everywhere": kept once, duplicates flagged.
    ollama = by_service["ollama"]
    assert ollama["action"] == "keep"
    assert any("second copy" in w for w in ollama["warnings"])
    assert all(n["source"] == "live" for n in result["nodes"])
    assert all(11434 in n["ports_in_use"] for n in result["nodes"])


def test_auto_optimize_uses_demo_history(demo_client, fake_executor):
    from app.services import executor as ex

    # Without a live listing, the latest metrics sample says what runs where.
    result = demo_client.post("/api/planner/auto-optimize?live=false").json()
    ollama = {r["service_id"]: r for r in result["recommendations"]}["ollama"]
    assert (ollama["action"], ollama["recommended_node_id"]) == ("keep", "node-popos")
    assert all(n["source"] == "metrics" for n in result["nodes"])
    assert not any("No Insights metrics" in n for n in result["notes"])

    # A live listing replaces those containers and adds ports, but the numbers still come from metrics.
    ps = ('{"ID":"abc","Names":"adguard","Image":"adguard/adguardhome","State":"running","Status":"Up",'
          '"Ports":"0.0.0.0:3080->3000/tcp","Labels":""}\n')
    fake_executor([(r"docker ps", ex.CommandResult(0, ps, ""))])
    result = demo_client.post("/api/planner/auto-optimize").json()
    ollama = {r["service_id"]: r for r in result["recommendations"]}["ollama"]
    assert ollama["action"] == "place"
    assert all(n["source"] == "metrics" for n in result["nodes"])
    assert all(3080 in n["ports_in_use"] for n in result["nodes"])


def test_deploy_preview(demo_client):
    data = demo_client.get("/api/deploy/preview/node-ubuntu-1").json()
    assert "services:" in data["compose_yaml"]
    assert "jellyfin" in data["compose_yaml"]
    assert "PUID" in data["env_content"]
    assert isinstance(data["warnings"], list)


def test_export_all_zip(demo_client):
    res = demo_client.get("/api/deploy/export-all")
    assert res.status_code == 200
    assert res.headers["content-type"] == "application/zip"
    assert len(res.content) > 500


def test_custom_service_lifecycle(client):
    svc = {
        "id": "my-app", "name": "My App", "category": "custom", "image": "nginx:alpine",
        "default_ports": [{"host": 8090, "container": 80}],
    }
    assert client.post("/api/services/custom", json=svc).status_code == 200
    assert client.post("/api/services/custom", json=svc).status_code == 409
    assert any(s["id"] == "my-app" and not s["builtin"] for s in client.get("/api/services").json())

    assert client.post("/api/services/allocations", json={"service_id": "my-app", "node_id": "node-local"}).status_code == 200
    preview = client.get("/api/deploy/preview/node-local").json()
    assert "nginx:alpine" in preview["compose_yaml"]

    assert client.delete("/api/services/custom/my-app").status_code == 200
    assert client.delete("/api/services/custom/ollama").status_code == 400


def test_builtin_id_cannot_be_custom(client):
    res = client.post("/api/services/custom", json={"id": "ollama", "name": "x", "category": "custom", "image": "x"})
    assert res.status_code == 409


def test_auth_token_required(client, monkeypatch):
    monkeypatch.setattr(settings, "api_token", "s3cret")
    assert client.get("/api/nodes").status_code == 401
    assert client.get("/api/nodes", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.get("/api/nodes", headers={"Authorization": "Bearer s3cret"}).status_code == 200
    assert client.get("/api/deploy/export-all?token=s3cret").status_code == 200
    assert client.get("/api/health").status_code == 200


def test_containers_and_actions(client, fake_executor):
    ps_row = {
        "ID": "abc123def4567890", "Names": "ollama", "Image": "ollama/ollama:latest", "State": "running",
        "Status": "Up 2 hours", "Ports": "0.0.0.0:11434->11434/tcp", "CreatedAt": "2026-01-01",
        "Labels": "com.docker.compose.project=homelab,com.docker.compose.service=ollama",
    }
    fake = fake_executor([
        (r"^docker ps", CommandResult(0, json.dumps(ps_row) + "\n", "")),
        (r"^docker logs", CommandResult(0, "line1\nline2\n", "")),
    ])
    data = client.get("/api/nodes/node-local/containers").json()
    assert data["running"] == 1
    c = data["containers"][0]
    assert c["name"] == "ollama" and c["compose_project"] == "homelab" and c["id"] == "abc123def456"

    assert client.post("/api/nodes/node-local/containers/ollama/restart").status_code == 200
    assert fake.commands[-1] == "docker restart ollama"

    assert client.post("/api/nodes/node-local/containers/ollama/explode").status_code == 400
    assert client.post("/api/nodes/node-local/containers/x;rm -rf/stop").status_code in (400, 404)

    logs = client.get("/api/nodes/node-local/containers/ollama/logs?tail=50")
    assert logs.text == "line1\nline2\n"
    assert "--tail 50" in fake.commands[-1]

    follow = client.get("/api/nodes/node-local/containers/ollama/logs?follow=true")
    assert "line1" in follow.text


def test_discover_updates_node(client, fake_executor):
    fake_executor([(r"nproc", CommandResult(0, "\n".join([
        "OS=Ubuntu 24.04 LTS", "CPU=16", "MEM_KB=65536000", "DISK_KB=1048576000",
        "DOCKER=Docker version 27.3.1", "COMPOSE=2.29.7", "DOCKER_INFO=", "RUNTIMES={}",
        "NVIDIA=NVIDIA GeForce RTX 4090, 24564",
    ]), ""))])
    data = client.post("/api/nodes/node-local/discover").json()
    node = data["node"]
    assert node["cpu_cores"] == 16
    assert node["gpu_vendor"] == "nvidia" and node["has_gpu"] is True
    assert node["gpu_vram_gb"] == 24.0


def test_unreachable_node_is_502(client, monkeypatch):
    from app.services import executor as ex

    def boom(node, timeout=None):
        raise ex.ExecutorError("SSH connection failed")
    monkeypatch.setattr(ex, "get_executor", boom)
    assert client.get("/api/nodes/node-local/containers").status_code == 502
    metrics = client.get("/api/nodes/node-local/metrics").json()
    assert metrics["reachable"] is False


def test_deploy_stream_writes_files_and_records_history(demo_client, fake_executor):
    fake = fake_executor([(r"docker compose", CommandResult(0, "Container jellyfin Started\n", ""))])
    res = demo_client.get("/api/deploy/execute/node-ubuntu-1/stream?pull=false")
    assert res.status_code == 200
    assert "[SUCCESS] Deployment completed" in res.text
    assert "/opt/homelab/docker-compose.yml" in fake.files
    assert "/opt/homelab/.env" in fake.files

    history = demo_client.get("/api/deploy/history?node_id=node-ubuntu-1").json()
    assert history[0]["status"] == "success" and history[0]["action"] == "up"


def test_deploy_failure_is_recorded(demo_client, fake_executor):
    fake_executor([(r"docker compose", CommandResult(1, "Error response from daemon\n", ""))])
    res = demo_client.get("/api/deploy/execute/node-ubuntu-1/stream")
    assert "[ERROR]" in res.text
    assert demo_client.get("/api/deploy/history").json()[0]["status"] == "error"


def test_jobs_lifecycle(demo_client, fake_executor, run_gpu_queue):
    state = {"Status": "running", "ExitCode": 0, "StartedAt": "2026-10-15T10:00:00Z", "FinishedAt": ""}
    fake = fake_executor([
        (r"^docker run", CommandResult(0, "f00dfeedbeef\n", "")),
        (r"^docker inspect", lambda cmd: CommandResult(0, json.dumps(state), "")),
    ])
    job = demo_client.post("/api/jobs", json={
        "name": "finetune", "node_id": "node-popos", "image": "pytorch/pytorch:latest",
        "command": ["python", "train.py", "--epochs", "3"], "gpus": "all",
        "env": {"WANDB_MODE": "offline"}, "volumes": [{"host_path": "./datasets", "container_path": "/data"}],
    }).json()
    assert job["status"] == "queued"
    run_gpu_queue()
    assert demo_client.get(f"/api/jobs/{job['id']}").json()["status"] == "running"
    run_cmd = next(c for c in fake.commands if c.startswith("docker run"))
    assert "--gpus all" in run_cmd
    assert "/home/homelab/homelab/datasets:/data:rw" in run_cmd

    state.update(Status="exited", ExitCode=0, FinishedAt="2026-10-15T11:00:00Z")
    refreshed = demo_client.get(f"/api/jobs/{job['id']}").json()
    assert refreshed["status"] == "succeeded"

    assert demo_client.delete(f"/api/jobs/{job['id']}").status_code == 200
    assert demo_client.get("/api/jobs").json() == []


def test_job_gpu_on_cpu_node_rejected(demo_client):
    res = demo_client.post("/api/jobs", json={
        "name": "x", "node_id": "node-ubuntu-2", "image": "alpine", "gpus": "1",
    })
    assert res.status_code == 400


def test_job_rejects_bad_gpu_spec(demo_client):
    res = demo_client.post("/api/jobs", json={
        "name": "x", "node_id": "node-popos", "image": "alpine", "gpus": "all; rm -rf /",
    })
    assert res.status_code == 422


def test_llm_endpoints(demo_client):
    eps = demo_client.get("/api/llm/endpoints").json()
    ollama = next(e for e in eps if e["service_id"] == "ollama")
    assert ollama["base_url"] == "http://192.168.1.103:11434"
    assert demo_client.get("/api/llm/nope/models").status_code == 404


@pytest.fixture
def fake_llama(monkeypatch):
    """Routes httpx.AsyncClient to an in-memory llama.cpp router; returns the request log."""
    import httpx

    requests = []

    def handler(req: httpx.Request) -> httpx.Response:
        requests.append((req.method, req.url.path, req.url.params.get("model"), json.loads(req.content or "null")))
        if req.url.path == "/models" and req.method == "GET":
            return httpx.Response(200, json={"data": [
                {"id": "ggml-org/gemma-3-4b-it-GGUF:Q4_K_M", "status": {"value": "loaded"}},
            ]})
        if req.url.path == "/models/sse":
            events = [
                {"model": "other/model:Q8_0", "event": "download_progress", "data": {"u": {"done": 1, "total": 1}}},
                {"model": "unsloth/Qwen3-8B-GGUF:Q4_K_M", "event": "download_progress",
                 "data": {"a": {"done": 512, "total": 1024}, "b": {"done": 0, "total": 1024}}},
                {"model": "unsloth/Qwen3-8B-GGUF:Q4_K_M", "event": "download_finished"},
            ]
            return httpx.Response(200, content="".join(f"data: {json.dumps(e)}\n\n" for e in events).encode())
        if req.url.path == "/models/load" and b"missing" in req.content:
            return httpx.Response(400, json={"error": {"code": 400, "message": "model not found"}})
        return httpx.Response(200, json={"success": True})

    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    return requests


def test_external_llamacpp_endpoint(client, fake_llama):
    assert client.post("/api/llm/external", json={"name": "x", "base_url": "http://h:1/v1"}).status_code == 422
    ep = client.post("/api/llm/external", json={"name": "desktop", "base_url": "http://192.168.1.50:8080/"}).json()
    assert ep["external"] and ep["api_kind"] == "llamacpp" and ep["base_url"] == "http://192.168.1.50:8080"
    assert ep["node_name"] == "192.168.1.50"
    sid = ep["service_id"]
    assert any(e["service_id"] == sid for e in client.get("/api/llm/endpoints").json())

    models = client.get(f"/api/llm/{sid}/models").json()
    assert models == [{**models[0], "name": "ggml-org/gemma-3-4b-it-GGUF:Q4_K_M",
                       "quantization": "Q4_K_M", "status": "loaded"}]

    assert client.post(f"/api/llm/{sid}/models/unload", json={"name": models[0]["name"]}).status_code == 200
    bad = client.post(f"/api/llm/{sid}/models/load", json={"name": "missing"})
    assert bad.status_code == 502 and "model not found" in bad.json()["detail"]

    log = client.post(f"/api/llm/{sid}/models/pull", json={"name": "unsloth/Qwen3-8B-GGUF"}).text
    assert "downloading 25% of 0.00 GB" in log and "[SUCCESS]" in log and "100%" not in log
    already = client.post(f"/api/llm/{sid}/models/pull", json={"name": "ggml-org/gemma-3-4b-it-GGUF"}).text
    assert "already downloaded" in already

    assert client.delete(f"/api/llm/{sid}/models/unsloth/Qwen3-8B-GGUF:Q4_K_M").status_code == 200
    assert ("DELETE", "/models", "unsloth/Qwen3-8B-GGUF:Q4_K_M", None) in fake_llama
    assert ("POST", "/models", None, {"model": "unsloth/Qwen3-8B-GGUF"}) in fake_llama

    assert client.delete(f"/api/llm/external/{sid}").status_code == 200
    assert client.get(f"/api/llm/{sid}/models").status_code == 404


@pytest.mark.skipif(not (frontend_dist / "index.html").exists(), reason="frontend not built")
def test_frontend_serving(client):
    res = client.get("/")
    assert res.status_code == 200
    assert "<html" in res.text.lower()
    assert client.get("/api/does-not-exist").status_code in (401, 404)


def test_upgrade_from_v1_database(fresh_db):
    """A database created by v1 (no connection_type / gpu_vendor columns) upgrades in place."""
    import sqlite3
    from fastapi.testclient import TestClient
    from app.main import app

    con = sqlite3.connect(settings.db_path)
    con.execute("""CREATE TABLE nodes (id TEXT PRIMARY KEY, name TEXT NOT NULL, hostname TEXT NOT NULL,
        os_type TEXT NOT NULL, cpu_cores INTEGER NOT NULL, ram_gb REAL NOT NULL, disk_gb REAL NOT NULL,
        has_gpu INTEGER NOT NULL, gpu_info TEXT NOT NULL, ssh_user TEXT NOT NULL, ssh_port INTEGER NOT NULL,
        ssh_auth_type TEXT NOT NULL, ssh_key_path TEXT, ssh_password TEXT, deploy_dir TEXT NOT NULL,
        is_portainer_server INTEGER NOT NULL, status TEXT NOT NULL, docker_version TEXT,
        containers_running INTEGER NOT NULL DEFAULT 0, last_checked TEXT, notes TEXT)""")
    con.execute("""INSERT INTO nodes VALUES ('node-popos', 'Pop', '192.168.1.103', 'pop_os', 12, 64, 2000, 1,
        'NVIDIA GeForce RTX 4070', 'u', 22, 'key', NULL, NULL, '/home/u', 0, 'online', NULL, 0, NULL, '')""")
    con.execute("""CREATE TABLE deployment_logs (id TEXT PRIMARY KEY, node_id TEXT NOT NULL,
        created_at TEXT NOT NULL, status TEXT NOT NULL, log_output TEXT NOT NULL)""")
    con.commit()
    con.close()

    with TestClient(app) as c:
        nodes = c.get("/api/nodes").json()
        assert [n["id"] for n in nodes] == ["node-popos"]  # existing fleet kept, no local node added
        assert nodes[0]["gpu_vendor"] == "nvidia" and nodes[0]["connection_type"] == "ssh"
        assert c.get("/api/deploy/history").status_code == 200

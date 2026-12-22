import asyncio
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app import database as db
from app.main import app
from app.models import GpuMetrics, HostMetrics, Job, LLMEndpoint, MLRun, Node
from app.services import docker_ops, executor as ex, gaming, host_agent, homeorch_ml_runner as runner, jobs, llm

OK = ex.CommandResult(0, "", "")
CARD = {"index": 0, "name": "NVIDIA GeForce RTX 4070", "utilization_percent": 97, "memory_used_mb": 9100,
        "memory_total_mb": 12282, "temperature_c": 71, "power_w": 180.5}
GPU_REQUEST = [{"Driver": "nvidia", "Count": -1, "Capabilities": [["gpu"]]}]


def container(name, requests=GPU_REQUEST, **extra):
    return json.dumps({"name": f"/{name}", "image": "img", "runtime": "runc", "requests": requests,
                       "env": [], "labels": {}, **extra})


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(gaming, "SETTLE_SECONDS", 0)
    host_agent.forget_gpu_failure()
    yield
    host_agent.forget_gpu_failure()


@pytest.fixture
def agent(monkeypatch):
    """A fake host agent. Change .reply to alter its answer; .calls counts requests."""
    class Agent:
        reply = httpx.Response(200, json={"gpus": [CARD], "error": None})
        calls = 0

    fake = Agent()

    def handler(request):
        fake.calls += 1
        assert request.url.path == "/gpu"
        if isinstance(fake.reply, Exception):
            raise fake.reply
        return fake.reply

    monkeypatch.setattr(host_agent, "transport", httpx.MockTransport(handler))
    return fake


@pytest.fixture
def docker(fake_executor):
    """A node whose GPU containers are .running; `docker stop` removes them, `docker start` adds them back."""
    class Docker:
        running = {}
        stuck = set()

        def __init__(self):
            self.running, self.stuck = {}, set()
            self.executor = fake_executor([
                (r"docker inspect --format '\{\"name\"", lambda _: ex.CommandResult(0, "\n".join(self.running.values()), "")),
                (r"^docker stop", self._stop),
                (r"^docker start", self._start),
            ])

        def _stop(self, command):
            name = command.split()[-1]
            if name in self.stuck:
                return ex.CommandResult(1, "", "permission denied")
            self.running.pop(name, None)
            return OK

        def _start(self, command):
            name = command.split()[-1]
            if name == "gone":
                return ex.CommandResult(1, "", "No such container: gone")
            self.running[name] = container(name)
            return OK

    return Docker()


def local_node(client):
    return next(n for n in client.get("/api/nodes").json() if n["connection_type"] == "local")


# --- readings ---------------------------------------------------------------

def test_local_gpu_is_read_through_the_host_agent_and_remembered(client, agent, docker):
    assert local_node(client)["gpu_vendor"] == "none"
    [gpu_node] = client.get("/api/gpu").json()
    assert gpu_node["gpus"][0]["memory_used_mb"] == 9100 and gpu_node["gpu_error"] is None
    node = local_node(client)
    assert node["has_gpu"] and node["gpu_vendor"] == "nvidia" and node["gpu_vram_gb"] == 12.0


def test_metrics_of_a_local_nvidia_node_include_the_host_gpu(agent, fake_executor):
    fake_executor()
    node = Node(id="n", name="PC", hostname="pc", connection_type="local", gpu_vendor="nvidia", has_gpu=True)
    assert docker_ops.host_metrics(node).gpus[0].temperature_c == 71
    remote = node.model_copy(update={"connection_type": "ssh"})
    calls = agent.calls
    assert docker_ops.host_metrics(remote).gpus == [] and agent.calls == calls


def test_agent_failure_is_explained_and_not_retried_at_once(agent):
    agent.reply = httpx.ConnectError("refused")
    gpus, error = host_agent.read_gpus()
    assert gpus == [] and "start-homeorch.ps1" in error
    assert host_agent.read_gpus()[1] == error and agent.calls == 1
    host_agent.forget_gpu_failure()
    agent.reply = httpx.Response(404, json={"detail": "Not found"})
    assert "older version" in host_agent.read_gpus()[1]


def test_nothing_is_listed_without_an_nvidia_gpu(client, agent, docker):
    agent.reply = httpx.Response(200, json={"gpus": [], "error": "nvidia-smi was not found"})
    assert client.get("/api/gpu").json() == [] and client.get("/api/gpu/gaming").json() == []


def test_gpu_containers_are_told_apart_from_the_rest(docker):
    docker.running = {
        "vllm": container("vllm", labels={"com.docker.compose.service": "vllm"}),
        "web": container("web", requests=None),
        "coral": container("coral", requests=[{"Driver": "", "Capabilities": [["tpu"]]}]),
        "plain-on-nvidia-runtime": container("plain", requests=None, runtime="nvidia"),
        "legacy": container("legacy", requests=None, runtime="nvidia", env=["NVIDIA_VISIBLE_DEVICES=all"]),
        "homeorch-job-1": container("homeorch-job-1", labels={"homeorch.job": "1"}),
    }
    found = docker_ops.list_gpu_containers(Node(id="n", name="n", hostname="n"))
    assert [(c.name, c.job_id) for c in found] == [("homeorch-job-1", "1"), ("legacy", None), ("vllm", None)]


# --- Gaming mode ------------------------------------------------------------

def test_gaming_mode_stops_gpu_work_and_restores_services(client, agent, docker):
    client.get("/api/gpu")
    node_id = local_node(client)["id"]
    job = client.post("/api/jobs", json={"name": "Fine-tune", "node_id": node_id, "image": "torch", "gpus": "all"}).json()
    assert job["status"] == "running"
    docker.running = {
        job["container_name"]: container(job["container_name"], labels={"homeorch.job": job["id"]}),
        "ollama": container("ollama"),
        "web": container("web", requests=None),
    }
    [before] = client.get("/api/gpu").json()
    assert [j["name"] for j in before["jobs"]] == ["Fine-tune"] and [c["name"] for c in before["containers"]] == ["ollama"]

    state = client.post(f"/api/gpu/{node_id}/gaming/start").json()
    assert state["phase"] == "ready" and state["problems"] == []
    assert state["free_mb"] == 3182 and state["total_mb"] == 12282
    assert state["stopped_containers"] == ["ollama"] and [j["id"] for j in state["stopped_jobs"]] == [job["id"]]
    assert list(docker.running) == ["web"]
    stopped = client.get(f"/api/jobs/{job['id']}").json()
    assert stopped["status"] == "cancelled" and stopped["error"] == "Stopped by Gaming mode"

    # GPU jobs are held; CPU jobs still run.
    payload = {"name": "x", "node_id": node_id, "image": "alpine"}
    held = client.post("/api/jobs", json={**payload, "gpus": "all"})
    assert held.status_code == 409 and "Gaming mode is on" in held.json()["detail"]
    assert client.post("/api/jobs", json=payload).json()["status"] == "running"

    state = client.post(f"/api/gpu/{node_id}/gaming/end").json()
    assert state["phase"] == "off" and state["problems"] == [] and "ollama" in docker.running
    assert client.post("/api/jobs", json={**payload, "gpus": "all"}).json()["status"] == "running"


def test_starting_twice_keeps_what_the_first_start_stopped(client, agent, docker):
    client.get("/api/gpu")
    node_id = local_node(client)["id"]
    docker.running = {"ollama": container("ollama")}
    client.post(f"/api/gpu/{node_id}/gaming/start")
    docker.running = {"vllm": container("vllm")}
    state = client.post(f"/api/gpu/{node_id}/gaming/start").json()
    assert state["stopped_containers"] == ["ollama", "vllm"]


def test_what_could_not_be_stopped_or_restarted_is_reported(client, agent, docker):
    client.get("/api/gpu")
    node_id = local_node(client)["id"]
    docker.running, docker.stuck = {"vllm": container("vllm"), "gone": container("gone")}, {"vllm"}
    state = client.post(f"/api/gpu/{node_id}/gaming/start").json()
    assert state["phase"] == "attention" and "vllm is still running: permission denied" in state["problems"]
    state = client.post(f"/api/gpu/{node_id}/gaming/end").json()
    assert state["phase"] == "off" and state["stopped_containers"] == ["gone"]
    assert "gone didn't start again" in state["problems"][0]
    assert client.post(f"/api/gpu/{node_id}/gaming/dismiss").json()["problems"] == []


def test_a_restart_while_freeing_leaves_a_way_out(client, agent, docker):
    client.get("/api/gpu")
    node_id = local_node(client)["id"]
    asyncio.run(db.save_setting(f"gaming:{node_id}", json.dumps(
        {"node_id": node_id, "phase": "freeing", "stopped_containers": ["ollama"]})))
    with TestClient(app):  # HomeOrch starts again
        pass
    [node] = client.get("/api/gpu/gaming").json()
    assert node["gaming"]["phase"] == "attention" and "restarted" in node["gaming"]["problems"][0]
    assert client.post(f"/api/gpu/{node_id}/gaming/end").json()["phase"] == "off"
    assert "ollama" in docker.running


def test_job_still_launching_when_gaming_starts_is_stopped(client, agent, docker):
    client.get("/api/gpu")
    node_id = local_node(client)["id"]

    def slow_pull(_):
        # Gaming mode starts while `docker run` is still pulling the image.
        asyncio.run(db.save_setting(f"gaming:{node_id}", json.dumps({"node_id": node_id, "phase": "ready"})))
        return OK

    docker.executor.rules.insert(0, (r"^docker run", slow_pull))
    job = client.post("/api/jobs", json={"name": "x", "node_id": node_id, "image": "big", "gpus": "all"}).json()
    assert job["status"] == "cancelled" and job["error"] == "Stopped by Gaming mode"
    assert any(c.startswith("docker stop") and job["container_name"] in c for c in docker.executor.commands)


def test_stopping_a_training_run_updates_the_run(client, agent, docker):
    client.get("/api/gpu")
    node_id = local_node(client)["id"]
    run = MLRun(id="abcdef1234", job_id="abcdef1234", plan_id="p", kind="train", name="Birds", framework="ultralytics",
                task="detect", node_id=node_id, status="running", created_at=db.now_iso(), output_dir="/x", epoch=3, epochs=50)
    asyncio.run(db.save_ml("ml_runs", run))
    docker.running = {"homeorch-job-abcdef1234": container("homeorch-job-abcdef1234", labels={"homeorch.job": "abcdef1234"})}
    [view] = client.get("/api/gpu").json()
    assert view["jobs"][0] == {"id": "abcdef1234", "name": "Birds", "training": True, "epoch": 3, "epochs": 50}
    # Progress comes from the run's own report, not from the last time ML Studio was open.
    docker.executor.rules.insert(0, (r"^cat /x/progress.json",
                                     ex.CommandResult(0, '{"epoch": 41, "epochs": 50}\n\x1e\n', "")))
    [view] = client.get("/api/gpu").json()
    assert view["jobs"][0]["epoch"] == 41
    client.post(f"/api/gpu/{node_id}/gaming/start")
    saved = asyncio.run(db.get_ml("ml_runs", "abcdef1234"))
    assert saved.status == "cancelled" and saved.summary == "Stopped by Gaming mode" and saved.epoch == 41


def test_training_stopped_by_gaming_mode_can_be_resumed_after_it(client, agent, docker):
    client.get("/api/gpu")
    node_id = local_node(client)["id"]
    run = MLRun(id="abcdef1234", job_id="abcdef1234", plan_id="p", kind="train", name="Birds", framework="ultralytics",
                task="detect", node_id=node_id, status="running", created_at=db.now_iso(), output_dir="/x", epoch=3, epochs=50)
    job = Job(id=run.id, name="Birds", node_id=node_id, image="img", gpus="all", status="running",
              container_name="homeorch-job-abcdef1234", created_at=run.created_at)
    asyncio.run(db.save_ml("ml_runs", run))
    asyncio.run(db.save_job(job))
    docker.executor.rules.insert(0, (r"^cat .*config\.json", ex.CommandResult(0, '{"run_id": "abcdef1234"}', "")))
    docker.running = {job.container_name: container(job.container_name, labels={"homeorch.job": run.id})}
    client.post(f"/api/gpu/{node_id}/gaming/start")
    held = client.post(f"/api/ml/runs/{run.id}/resume")
    assert held.status_code == 409 and "Gaming mode is on" in held.json()["detail"]
    assert [j["id"] for j in client.post(f"/api/gpu/{node_id}/gaming/end").json()["stopped_jobs"]] == [run.id]
    assert client.post(f"/api/ml/runs/{run.id}/resume").json()["status"] == "running"
    [node] = client.get("/api/gpu/gaming").json()
    assert node["gaming"]["stopped_jobs"] == []


def test_models_outside_homeorch_are_unloaded_or_reported(client, agent, docker, monkeypatch):
    client.get("/api/gpu")
    node_id = local_node(client)["id"]
    for name, port, kind in (("Native Ollama", 11434, "ollama"), ("vLLM in WSL", 8001, "openai"), ("Elsewhere", 1, "ollama")):
        host = "10.9.9.9" if name == "Elsewhere" else "host.docker.internal"
        client.post("/api/llm/external", json={"name": name, "base_url": f"http://{host}:{port}", "api_kind": kind})
    requests = []

    def serve(request):
        requests.append((request.method, str(request.url), request.content))
        if request.url.path == "/api/ps":
            return httpx.Response(200, json={"models": [{"name": "qwen", "size_vram": 5 * 1024 ** 3},
                                                        {"name": "in-ram", "size_vram": 0}]})
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": "llama"}]})
        return httpx.Response(200, json={"done": True})

    real = httpx.AsyncClient
    monkeypatch.setattr(llm.httpx, "AsyncClient", lambda **kw: real(**{**kw, "transport": httpx.MockTransport(serve)}))
    [view] = client.get("/api/gpu").json()
    assert [(m["name"], m["vram_mb"], m["can_unload"]) for m in sorted(view["models"], key=lambda m: m["name"])] == [
        ("llama", None, False), ("qwen", 5120, True)]
    state = client.post(f"/api/gpu/{node_id}/gaming/start").json()
    assert state["unloaded_models"] == ["qwen"] and state["phase"] == "attention"
    assert state["problems"] == ["llama is still loaded in vLLM in WSL: this server can't unload it. "
                                 "Close the server to free its memory."]
    [(_, url, body)] = [r for r in requests if r[0] == "POST"]
    assert url == "http://host.docker.internal:11434/api/generate" and json.loads(body) == {"model": "qwen", "keep_alive": 0}
    assert not any("10.9.9.9" in r[1] for r in requests)


def test_gaming_mode_needs_an_nvidia_gpu(client, agent, docker):
    agent.reply = httpx.Response(200, json={"gpus": [], "error": "none"})
    res = client.post(f"/api/gpu/{local_node(client)['id']}/gaming/start")
    assert res.status_code == 409


# --- clean stops ------------------------------------------------------------

def test_jobs_run_under_init_so_stop_signals_arrive():
    job = Job(id="1", name="x", node_id="n", image="img", container_name="c", created_at="now")
    assert jobs.build_run_command(job, Node(id="n", name="n", hostname="n")).startswith("docker run -d --init ")


def test_stopped_training_script_reports_cancelled(tmp_path):
    import signal
    import subprocess
    import sys
    config = {"output_dir": str(tmp_path / "out"), "models_dir": str(tmp_path / "models"), "kind": "train",
              "run_id": "r", "framework": "ultralytics", "task": "detect", "model": "m", "device": "0"}
    (tmp_path / "config.json").write_text(json.dumps(config))
    (tmp_path / "ultralytics.py").write_text("import time\nprint('importing', flush=True)\ntime.sleep(30)\n")
    proc = subprocess.Popen([sys.executable, runner.__file__, str(tmp_path / "config.json")], stdout=subprocess.PIPE,
                            text=True, env={"PYTHONPATH": str(tmp_path), "PYTHONUNBUFFERED": "1"})
    while "importing" not in proc.stdout.readline():
        pass
    proc.send_signal(signal.SIGTERM)
    assert proc.wait(timeout=10) == 143
    assert json.loads((tmp_path / "out" / "result.json").read_text())["status"] == "cancelled"

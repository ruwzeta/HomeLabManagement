import asyncio
import json
import re

import httpx
import pytest

from app import database as db
from app.models import LLMEndpoint, Node
from app.services import docker_ops, executor as ex, gpu_jobs, gpu_queue, host_agent, llm

OK = ex.CommandResult(0, "", "")
FAILED = ex.CommandResult(1, "", "No such container")
GPU_REQUEST = [{"Driver": "nvidia", "Count": -1, "Capabilities": [["gpu"]]}]
NODE = "pc"


class Machine:
    """A PC with one 12 GB card. Containers are {name: GB of GPU memory}; jobs report through their files."""

    def __init__(self, fake_executor):
        self.running, self.exited, self.saved_epochs = {}, {}, set()
        self.job_vram, self.other_vram, self.on_run = 6.0, 1.0, None
        self.executor = fake_executor([
            (r"nvidia-smi", self._smi),
            (r"docker inspect --format '\{\"name\"", self._containers),
            (r"^docker inspect", self._inspect),
            (r"^docker run", self._run),
            (r"^docker stop", self._stop),
            (r"^docker start", self._start),
            (r"docker rm -f", self._rm),
            (r"^test -f .*resume\.pt", lambda c: OK if self._run_id(c) in self.saved_epochs else FAILED),
        ])

    @staticmethod
    def _run_id(command):
        return re.search(r"/runs/(\w+)", command)[1]

    def _smi(self, _):
        used = int((self.other_vram + sum(self.running.values())) * 1024)
        card = f"0, NVIDIA GeForce RTX 4070, 50, {used}, 12288, 60, 100"
        return ex.CommandResult(0, f"{docker_ops._SECTION}\n" * 6 + card, "")

    def _containers(self, _):
        rows = [{"name": f"/{n}", "image": "img", "runtime": "runc", "requests": GPU_REQUEST, "env": [],
                 "labels": {"homeorch.job": n.removeprefix("homeorch-job-")} if n.startswith("homeorch-job-") else {}}
                for n in self.running]
        return ex.CommandResult(0, "\n".join(json.dumps(r) for r in rows), "")

    def _inspect(self, command):
        name = command.split()[-1]
        if name in self.running:
            return ex.CommandResult(0, json.dumps({"Status": "running", "StartedAt": "x"}), "")
        if name in self.exited:
            return ex.CommandResult(0, json.dumps({"Status": "exited", "ExitCode": self.exited[name], "FinishedAt": "y"}), "")
        return FAILED

    def _run(self, command):
        if self.on_run:
            self.on_run()
        self.running[re.search(r"--name (\S+)", command)[1]] = self.job_vram
        return OK

    def finish(self, job_id, code=0):
        self.exited[f"homeorch-job-{job_id}"] = code
        self.running.pop(f"homeorch-job-{job_id}")

    def _stop(self, command):
        name = command.split()[-1]
        if name in self.running:
            self.running.pop(name)
            self.exited[name] = 143
        return OK

    def _start(self, command):
        self.running[command.split()[-1]] = self.exited.pop(command.split()[-1], 0) and 5.0
        return OK

    def _rm(self, command):
        name = re.search(r"docker rm -f (\S+)", command)[1]
        self.running.pop(name, None)
        self.exited.pop(name, None)
        return OK

    @property
    def jobs(self):
        return [n.removeprefix("homeorch-job-") for n in self.running if n.startswith("homeorch-job-")]


@pytest.fixture
def machine(client, fake_executor):
    asyncio.run(db.save_node(Node(id=NODE, name="PC", hostname="10.0.0.9", connection_type="ssh", has_gpu=True,
                                  gpu_vendor="nvidia", gpu_vram_gb=12, gpu_count=1, deploy_dir="/srv")))
    return Machine(fake_executor)


@pytest.fixture
def train(client, machine):
    plan = {}

    def start(**extra):
        if not plan:
            ds = client.post("/api/ml/datasets", json={"name": "b", "node_id": NODE, "path": "/mnt/b"}).json()
            plan.update(client.post("/api/ml/plans", json={"name": "Birds", "dataset_id": ds["id"]}).json())
        run = client.post("/api/ml/runs", json={"plan_id": plan["id"], "kind": "train", **extra})
        assert run.status_code == 200, run.text
        return run.json()
    return start


def add_job(client, name="Batch", **extra):
    return client.post("/api/jobs", json={"name": name, "node_id": NODE, "image": "torch", "gpus": "all", **extra}).json()


def queue(client):
    return [(j["name"], j["status"], j["note"]) for j in client.get("/api/gpu/queue").json()["jobs"]]


def config(machine, run):
    return json.loads(machine.executor.files[f"{run['output_dir']}/config.json"])


@pytest.mark.parametrize("start,end,inside,outside", [
    ("23:00", "07:00", ["23:00", "00:00", "06:59"], ["07:00", "12:00", "22:59"]),
    ("01:00", "05:30", ["01:00", "05:29"], ["00:59", "05:30", "23:00"]),
])
def test_overnight_hours(start, end, inside, outside):
    from datetime import datetime
    cfg = gpu_queue.QueueSettings(start=start, end=end)
    at = lambda t: gpu_queue.is_overnight(cfg, datetime.fromisoformat(f"2026-12-22T{t}"))  # noqa: E731
    assert all(at(t) for t in inside) and not any(at(t) for t in outside)
    assert [gpu_queue.spoken(t) for t in ("23:00", "07:30", "00:00", "12:00")] == ["11 PM", "7:30 AM", "12 AM", "12 PM"]


def test_training_runs_at_night_pauses_at_seven_and_continues(client, machine, train, run_gpu_queue):
    run = train()
    assert run["status"] == "queued" and run["when"] == "overnight"
    run_gpu_queue("22:59")
    assert machine.jobs == []
    run_gpu_queue("23:00")
    assert machine.jobs == [run["id"]] and config(machine, run)["resume"] is False
    run_gpu_queue("06:59")
    assert machine.jobs == [run["id"]]

    machine.saved_epochs.add(run["id"])
    machine.executor.files[f"{run['output_dir']}/progress.json"] = ""
    machine.executor.rules.insert(0, (r"^cat .*progress\.json", ex.CommandResult(0, '{"epoch": 12, "epochs": 100}\n\x1e\n{"status": "cancelled"}', "")))
    run_gpu_queue("07:00")
    assert machine.jobs == []
    paused = client.get(f"/api/ml/runs/{run['id']}").json()
    assert paused["status"] == "queued" and paused["epoch"] == 12 and paused["finished_at"] is None
    run_gpu_queue("12:00")
    assert machine.jobs == []
    run_gpu_queue("23:01")
    assert machine.jobs == [run["id"]] and config(machine, run)["resume"] is True


def test_let_it_finish_keeps_training_past_seven(client, machine, train, run_gpu_queue):
    run = train()
    run_gpu_queue("23:00")
    view = client.post(f"/api/gpu/queue/{run['id']}/when", json={"when": "now"}).json()
    assert view["jobs"][0]["when"] == "now" and view["jobs"][0]["note"] == ""
    run_gpu_queue("07:00")
    assert machine.jobs == [run["id"]]


def test_other_overnight_jobs_are_left_to_finish(client, machine, run_gpu_queue):
    job = add_job(client, when="overnight")
    run_gpu_queue("12:00")
    assert machine.jobs == []
    run_gpu_queue("23:00")
    run_gpu_queue("07:00")
    assert machine.jobs == [job["id"]]


def test_one_at_a_time_with_training_first(client, machine, train, run_gpu_queue):
    first, second = add_job(client, "First"), add_job(client, "Second")
    run = train(when="now")
    run_gpu_queue()
    assert machine.jobs == [run["id"]]
    assert [note for *_, note in queue(client)] == ["", f"Next, after {run['name']}", f"Next, after {run['name']}"]
    run_gpu_queue()
    assert machine.jobs == [run["id"]]
    machine.finish(run["id"])
    run_gpu_queue()
    assert machine.jobs == [first["id"]]
    client.post(f"/api/jobs/{first['id']}/cancel")
    run_gpu_queue()
    assert machine.jobs == [second["id"]]


def test_finished_training_is_not_started_again(client, machine, train, run_gpu_queue):
    run = train()
    run_gpu_queue("23:00")
    machine.executor.rules.insert(0, (r"^cat .*progress\.json", ex.CommandResult(0, '\n\x1e\n{"status": "succeeded", "summary": "done"}', "")))
    machine.finish(run["id"])
    run_gpu_queue("07:00")  # finished in the very minute it would be paused
    done = client.get(f"/api/ml/runs/{run['id']}").json()
    assert done["status"] == "succeeded" and done["summary"] == "done"
    run_gpu_queue("23:00")
    assert machine.jobs == []


def test_queued_jobs_are_cancelled_without_docker(client, machine, train):
    job, run = add_job(client), train()
    machine.executor.commands.clear()
    assert client.post(f"/api/jobs/{job['id']}/cancel").json()["status"] == "cancelled"
    assert client.post(f"/api/ml/runs/{run['id']}/cancel").json()["status"] == "cancelled"
    assert not any("docker" in c for c in machine.executor.commands)
    assert queue(client) == []
    assert client.post(f"/api/gpu/queue/{job['id']}/when", json={"when": "now"}).status_code == 409


# --- making room ------------------------------------------------------------

def low_priority(client, *names):
    res = client.put("/api/gpu/queue/settings", json={"low_priority": {NODE: list(names)}})
    assert res.status_code == 200, res.text


def test_low_priority_services_make_room_and_come_back(client, machine, train, run_gpu_queue):
    machine.running = {"ollama": 5.0, "frigate": 1.0}
    machine.other_vram = 4.0
    low_priority(client, "ollama")
    run = train()
    run_gpu_queue("23:00")
    assert set(machine.running) == {"frigate", f"homeorch-job-{run['id']}"}
    assert client.get("/api/gpu/queue").json()["stopped_services"] == {NODE: ["ollama"]}
    run_gpu_queue("03:00")
    assert "ollama" not in machine.running
    run_gpu_queue("07:00")
    assert set(machine.running) == {"frigate", "ollama"}
    assert client.get("/api/gpu/queue").json()["stopped_services"] == {}


def test_nothing_is_stopped_when_the_job_fits(client, machine, train, run_gpu_queue):
    machine.running, machine.other_vram = {"ollama": 0.5}, 0.0
    low_priority(client, "ollama")
    run = train()
    run_gpu_queue("23:00")
    assert set(machine.running) == {"ollama", f"homeorch-job-{run['id']}"}


def test_a_job_that_does_not_fit_waits_and_says_why(client, machine, train, run_gpu_queue):
    machine.running, machine.other_vram = {"ollama": 1.0}, 11.0  # a game, say
    low_priority(client, "ollama")
    train(when="now")
    run_gpu_queue()
    assert set(machine.running) == {"ollama"}  # stopped, didn't help, started again
    [(_, status, note)] = queue(client)
    assert status == "queued" and re.fullmatch(r"Needs about \d+\.\d GB of GPU memory, and \d\.\d GB is free", note)
    machine.executor.commands.clear()
    run_gpu_queue()
    assert not any(c.startswith("docker stop") for c in machine.executor.commands)  # not over and over
    machine.other_vram = 0.0
    run_gpu_queue()
    assert len(machine.jobs) == 1


def test_a_job_of_unknown_size_unloads_models_first(client, machine, run_gpu_queue, monkeypatch):
    calls = []

    def serve(request):
        calls.append(request.url.path)
        if request.url.path == "/api/ps":
            return httpx.Response(200, json={"models": [{"name": "qwen", "size_vram": 5 * 1024 ** 3}]})
        assert machine.jobs == []
        return httpx.Response(200, json={"done": True})

    real = httpx.AsyncClient
    monkeypatch.setattr(llm.httpx, "AsyncClient", lambda **kw: real(**{**kw, "transport": httpx.MockTransport(serve)}))
    ollama = LLMEndpoint(service_id="o", service_name="Ollama", node_id=NODE, node_name="PC",
                         base_url="http://10.0.0.9:11434", api_kind="ollama")
    job = add_job(client)
    run_gpu_queue(endpoints=[ollama])
    assert calls[-1] == "/api/generate" and machine.jobs == [job["id"]]


# --- Gaming mode, restarts and failures -------------------------------------

def test_gaming_mode_pauses_and_the_queue_goes_on_after_it(client, machine, train, run_gpu_queue):
    run, job = train(), add_job(client, when="overnight")
    run_gpu_queue("23:00")
    client.post(f"/api/gpu/{NODE}/gaming/start")
    assert machine.jobs == []
    run_gpu_queue("23:30")
    assert machine.jobs == [] and {n for *_, n in queue(client)} == {"Waits until Gaming mode ends"}
    client.post(f"/api/gpu/{NODE}/gaming/end")
    run_gpu_queue("00:30")
    assert machine.jobs == [run["id"]]
    assert client.get(f"/api/jobs/{job['id']}").json()["status"] == "queued"


def test_job_still_launching_when_gaming_starts_goes_back(client, machine, run_gpu_queue):
    job = add_job(client)
    machine.on_run = lambda: asyncio.run(db.save_setting(f"gaming:{NODE}", json.dumps({"node_id": NODE, "phase": "ready"})))
    run_gpu_queue()
    assert machine.jobs == [] and client.get(f"/api/jobs/{job['id']}").json()["status"] == "queued"


def test_job_cancelled_while_launching_is_removed(client, machine, run_gpu_queue):
    job = add_job(client)

    async def cancel():
        saved = await db.get_job(job["id"])
        saved.status = "cancelled"
        await db.save_job(saved)

    machine.on_run = lambda: asyncio.run(cancel())
    run_gpu_queue()
    assert machine.jobs == [] and client.get(f"/api/jobs/{job['id']}").json()["status"] == "cancelled"


def test_job_deleted_while_launching_is_removed(client, machine, run_gpu_queue):
    job = add_job(client)
    machine.on_run = lambda: asyncio.run(db.delete_job(job["id"]))
    run_gpu_queue()
    assert machine.jobs == [] and client.get("/api/jobs").json() == []


def test_a_failed_start_is_reported_and_the_next_job_runs(client, machine, run_gpu_queue):
    bad, good = add_job(client, "Bad"), add_job(client, "Good")
    machine.executor.rules.insert(0, (r"^docker run", ex.CommandResult(125, "", "pull access denied")))
    run_gpu_queue()
    failed = client.get(f"/api/jobs/{bad['id']}").json()
    assert failed["status"] == "failed" and "pull access denied" in failed["error"]
    machine.executor.rules.pop(0)
    run_gpu_queue()
    assert machine.jobs == [good["id"]]


@pytest.mark.parametrize("container,status", [("running", "running"), ("finished", "succeeded"), (None, "running")])
def test_restart_of_homeorch_while_starting_a_job(client, machine, run_gpu_queue, container, status):
    job = add_job(client)

    async def leave_pending():
        saved = await db.get_job(job["id"])
        saved.status = "pending"
        await db.save_job(saved)

    asyncio.run(leave_pending())
    if container:
        machine.running[f"homeorch-job-{job['id']}"] = 6.0
    if container == "finished":
        machine.finish(job["id"])
    machine.executor.commands.clear()
    run_gpu_queue()
    run_gpu_queue()
    assert any(c.startswith("docker run") for c in machine.executor.commands) is (container is None)
    assert client.get(f"/api/jobs/{job['id']}").json()["status"] == status


@pytest.mark.parametrize("started", [True, False])
def test_connection_lost_while_starting_a_job(client, machine, run_gpu_queue, started):
    job = add_job(client)
    name = f"homeorch-job-{job['id']}"

    def lose_connection(_):
        if started:
            machine.running[name] = 6.0
        return ex.CommandResult(ex.NO_ANSWER, "", "Remote command failed: connection lost")

    machine.executor.rules.insert(0, (r"^docker run", lose_connection))
    run_gpu_queue()
    [(_, status, note)] = queue(client)
    assert status == "pending" and "connection lost" in note
    machine.executor.rules.pop(0)
    waiting = add_job(client, "Next")
    if started:
        machine.finish(job["id"])
    machine.executor.rules.insert(0, (r"^docker inspect --format '\{\{", ex.CommandResult(ex.NO_ANSWER, "", "timed out")))
    machine.executor.commands.clear()
    run_gpu_queue()  # the node doesn't say whether the container is there
    machine.executor.rules.pop(0)
    assert queue(client)[0][1] == "pending" and machine.jobs == []  # so the next job waits too
    client.post(f"/api/jobs/{waiting['id']}/cancel")
    run_gpu_queue()
    assert any(c.startswith("docker run") for c in machine.executor.commands) is not started
    assert client.get(f"/api/jobs/{job['id']}").json()["status"] == ("succeeded" if started else "running")


@pytest.mark.parametrize("change", ["cancel", "delete"])
@pytest.mark.parametrize("container", [True, False])
def test_job_cancelled_or_deleted_while_an_interrupted_start_is_checked(client, machine, run_gpu_queue, change, container):
    job = add_job(client)
    name = f"homeorch-job-{job['id']}"

    async def leave_pending():
        saved = await db.get_job(job["id"])
        saved.status = "pending"
        await db.save_job(saved)

    async def change_job():
        if change == "delete":
            return await db.delete_job(job["id"])
        saved = await db.get_job(job["id"])
        saved.status = "cancelled"
        await db.save_job(saved)

    def inspect(_):
        asyncio.run(change_job())
        return ex.CommandResult(0, json.dumps({"Status": "running", "StartedAt": "x"}), "") if container else FAILED

    asyncio.run(leave_pending())
    machine.executor.rules.insert(0, (r"^docker inspect --format '\{\{", inspect))
    machine.executor.commands.clear()
    run_gpu_queue()
    saved = asyncio.run(db.get_job(job["id"]))
    assert saved is None if change == "delete" else saved.status == "cancelled"
    assert not any(c.startswith("docker run") for c in machine.executor.commands)


def test_training_that_finished_during_a_restart_keeps_its_result(client, machine, train, run_gpu_queue):
    run = train(when="now")

    async def leave_pending():
        saved = await db.get_job(run["id"])
        saved.status = "pending"
        await db.save_job(saved)

    asyncio.run(leave_pending())
    machine.running[f"homeorch-job-{run['id']}"] = 6.0
    machine.finish(run["id"])
    machine.executor.rules.insert(0, (r"^cat .*progress\.json", ex.CommandResult(0, '\n\x1e\n{"status": "succeeded", "summary": "done"}', "")))
    run_gpu_queue()
    assert client.get(f"/api/ml/runs/{run['id']}").json()["summary"] == "done" and machine.jobs == []


@pytest.mark.parametrize("device,stops", [("all", True), ("auto", False)])
def test_every_card_a_training_run_uses_is_checked(client, machine, train, run_gpu_queue, device, stops):
    asyncio.run(db.save_node(Node(id=NODE, name="PC", hostname="10.0.0.9", connection_type="ssh", has_gpu=True,
                                  gpu_vendor="nvidia", gpu_vram_gb=12, gpu_count=2, deploy_dir="/srv")))

    def two_cards(_):  # the service sits on the second one
        used = 11000 if "ollama" in machine.running else 500
        rows = f"0, RTX, 5, 500, 12288, 50, 90\n1, RTX, 5, {used}, 12288, 50, 90"
        return ex.CommandResult(0, f"{docker_ops._SECTION}\n" * 6 + rows, "")

    machine.executor.rules.insert(0, (r"nvidia-smi", two_cards))
    machine.running = {"ollama": 10.0}
    low_priority(client, "ollama")
    run = train(when="now", device=device)
    run_gpu_queue()
    assert machine.jobs == [run["id"]] and ("ollama" not in machine.running) is stops


def test_a_status_check_does_not_undo_a_pause(client, machine, run_gpu_queue):
    job_id = add_job(client)["id"]
    run_gpu_queue()

    async def check_during_pause():
        node, stale = await db.get_node_by_id(NODE), await db.get_job(job_id)
        await gpu_jobs.stop_and_requeue(node, await db.get_job(job_id))
        return await gpu_jobs.refresh_job(node, stale)  # read before the pause, answered after it

    assert asyncio.run(check_during_pause()).status == "queued"
    assert asyncio.run(db.get_job(job_id)).status == "queued"


def test_settings_are_checked(client):
    put = lambda **s: client.put("/api/gpu/queue/settings", json=s).status_code  # noqa: E731
    assert put(start="22:00", end="06:30") == 200
    assert client.get("/api/gpu/queue").json()["settings"]["end"] == "06:30"
    assert put(start="25:00") == 422 and put(start="07:00", end="07:00") == 422


def test_the_pc_is_kept_awake_while_jobs_wait(client, fake_executor, run_gpu_queue, monkeypatch):
    calls = []

    def answer(request):
        calls.append(request.url.path)
        card = {"index": 0, "name": "RTX", "memory_used_mb": 100, "memory_total_mb": 12288}
        return httpx.Response(200, json={"gpus": [card], "error": None})

    monkeypatch.setattr(host_agent, "transport", httpx.MockTransport(answer))
    host_agent.forget_gpu_failure()
    fake_executor()
    client.get("/api/gpu")
    node = next(n for n in client.get("/api/nodes").json() if n["connection_type"] == "local")
    run_gpu_queue()
    assert "/awake" not in calls
    client.post("/api/jobs", json={"name": "x", "node_id": node["id"], "image": "a", "gpus": "all", "when": "overnight"})
    run_gpu_queue()
    assert "/awake" in calls

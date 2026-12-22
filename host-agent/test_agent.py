"""Integration tests for the host agent: real processes, real sockets (run with pytest)."""

import json
import socket
import subprocess
import sys
import threading
import time
import types
import urllib.error
import urllib.request
from pathlib import Path

import psutil
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import agent  # noqa: E402

TOKEN = "test-token"


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_listening(port: int, timeout: float = 10) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) == 0:
                return
        time.sleep(0.1)
    raise AssertionError(f"port {port} never started listening")


def wait_closed(port: int, timeout: float = 10) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) != 0:
                return
        time.sleep(0.1)
    raise AssertionError(f"port {port} is still open")


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setattr(agent, "LOG_DIR", tmp_path / "logs")
    state = agent.State(tmp_path / "state.json")
    port = free_port()
    server = agent.make_server("127.0.0.1", port, TOKEN, state)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def call(method, path, body=None, token=TOKEN, raw=False, headers=None):
        req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", method=method,
                                     data=json.dumps(body).encode() if body is not None else None,
                                     headers=headers or {})
        if token:
            req.add_header("Authorization", f"Bearer {token}")
        if body is not None:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=20) as res:
                data = res.read().decode()
                return res.status, (data if raw else json.loads(data))
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode())

    yield call
    server.shutdown()


@pytest.fixture
def adhoc_server(tmp_path):
    """A dev server started 'from a terminal': sh -c wrapping python -m http.server."""
    port = free_port()
    proc = subprocess.Popen(["/bin/sh", "-c", f"{sys.executable} -m http.server {port} --bind 127.0.0.1; true"],
                            cwd=tmp_path, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    wait_listening(port)
    yield proc, port
    for p in psutil.Process(proc.pid).children(recursive=True) if psutil.pid_exists(proc.pid) else []:
        p.kill()
    proc.kill()


def test_health_needs_no_token_but_servers_do(api):
    status, data = api("GET", "/health", token=None)
    assert status == 200 and data["status"] == "ok" and data["auth_required"]
    status, _ = api("GET", "/servers", token=None)
    assert status == 401
    status, _ = api("GET", "/servers", token="wrong")
    assert status == 401


def test_browser_requests_are_refused_even_with_the_token(api):
    profile = {"name": "x", "cwd": "/tmp", "command": "true"}
    for headers in ({"Origin": "https://evil.example.com"}, {"Sec-Fetch-Site": "cross-site"},
                    {"Host": "rebind.attacker.net:8765"}):
        status, data = api("POST", "/profiles", profile, headers=headers)
        assert status == 403, headers
    status, _ = api("GET", "/servers", headers={"Host": "host.docker.internal:8765"})
    assert status == 200


def test_detects_dev_server_grouped_under_launcher(api, adhoc_server, tmp_path):
    proc, port = adhoc_server
    status, data = api("GET", "/servers")
    assert status == 200
    match = [s for s in data["servers"] if any(p["port"] == port for p in s["ports"])]
    assert len(match) == 1
    srv = match[0]
    assert srv["pid"] == proc.pid                       # the `sh -c` wrapper, not just python
    assert srv["framework"] == "Python http.server"
    assert srv["kind"] == "dev"
    assert srv["cwd"] == str(tmp_path) and srv["project"] == tmp_path.name
    assert srv["ports"][0]["local_only"] is True
    assert srv["managed"] is False and srv["restartable"] and srv["stoppable"]


def test_stop_kills_whole_tree(api, adhoc_server):
    proc, port = adhoc_server
    child = psutil.Process(proc.pid).children()[0].pid
    status, data = api("POST", f"/servers/{proc.pid}/stop")
    assert status == 200, data
    assert child in data["pids"]
    wait_closed(port)
    proc.wait(timeout=5)
    assert not psutil.pid_exists(child) or psutil.Process(child).status() == psutil.STATUS_ZOMBIE


def test_restart_relaunches_same_command_with_logs(api, adhoc_server, tmp_path):
    proc, port = adhoc_server
    status, data = api("POST", f"/servers/{proc.pid}/restart")
    assert status == 200, data
    new_pid = data["pid"]
    assert new_pid != proc.pid
    wait_listening(port)
    status, data = api("GET", "/servers")
    srv = next(s for s in data["servers"] if any(p["port"] == port for p in s["ports"]))
    assert srv["pid"] == new_pid and srv["managed"] and srv["has_logs"]
    assert srv["cwd"] == str(tmp_path)
    urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5).read()
    time.sleep(0.3)
    status, logs = api("GET", f"/servers/{new_pid}/logs", raw=True)
    assert status == 200 and "GET / HTTP" in logs
    assert api("POST", f"/servers/{new_pid}/stop")[0] == 200
    wait_closed(port)


def test_profiles_lifecycle(api, tmp_path):
    port = free_port()
    body = {"name": "docs", "cwd": str(tmp_path), "command": f"{sys.executable} -m http.server {port}", "port": port}
    status, prof = api("POST", "/profiles", body)
    assert status == 200 and prof["id"]
    pid = prof["id"]

    status, profiles = api("GET", "/profiles")
    assert profiles[0]["running"] is False

    status, data = api("POST", f"/profiles/{pid}/start")
    assert status == 200, data
    wait_listening(port)
    assert api("POST", f"/profiles/{pid}/start")[0] == 409          # already running

    status, profiles = api("GET", "/profiles")
    assert profiles[0]["running"] and profiles[0]["managed"]

    status, data = api("GET", "/servers")
    srv = next(s for s in data["servers"] if any(p["port"] == port for p in s["ports"]))
    assert srv["profile_id"] == pid

    status, logs = api("GET", f"/profiles/{pid}/logs", raw=True)
    assert "starting in" in logs

    assert api("POST", f"/profiles/{pid}/stop")[0] == 200
    wait_closed(port)

    status, upd = api("PUT", f"/profiles/{pid}", {**body, "name": "docs2"})
    assert upd["name"] == "docs2" and upd["id"] == pid
    assert api("DELETE", f"/profiles/{pid}")[0] == 200
    assert api("GET", "/profiles")[1] == []


def test_profile_validation(api, tmp_path):
    assert api("POST", "/profiles", {"name": "x"})[0] == 400
    assert api("POST", "/profiles", {"name": "x", "cwd": str(tmp_path), "command": "true", "port": "abc"})[0] == 400
    status, prof = api("POST", "/profiles", {"name": "x", "cwd": str(tmp_path / "missing"), "command": "true"})
    assert status == 200
    status, data = api("POST", f"/profiles/{prof['id']}/start")
    assert status == 400 and "does not exist" in data["detail"]


def test_refuses_to_stop_interactive_shell_and_agent(api):
    status, _ = api("POST", f"/servers/{agent.SELF_PID}/stop")
    assert status == 403
    shell = subprocess.Popen(["/bin/bash", "-i"], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
    try:
        time.sleep(0.3)
        status, _ = api("POST", f"/servers/{shell.pid}/stop")
        assert status == 403
    finally:
        shell.kill()


def test_unknown_pid(api):
    assert api("POST", "/servers/999999/stop")[0] == 404


def test_framework_detection():
    d = agent.detect_framework
    assert d("node C:/x/node_modules/vite/bin/vite.js", "node.exe") == "Vite"
    assert d("node node_modules/next/dist/bin/next dev", "node") == "Next.js"
    assert d("python -m uvicorn app.main:app --reload", "python") == "Uvicorn"
    assert d("python manage.py runserver 0.0.0.0:8000", "python") == "Django"
    assert d("ollama serve", "ollama") == "Ollama"
    assert d("node server.js", "node.exe") == "Node.js"
    assert agent.classify("com.docker.backend.exe", "", True) == "docker"
    assert agent.classify("svchost.exe", "", True) == "system"
    assert agent.classify("node.exe", "node server.js", False) == "system"
    assert agent.classify("wslrelay.exe", "", True) == "wsl"
    assert agent.classify("Discord.exe", "Discord.exe", True) == "other"


def test_framework_prefers_listener_over_launcher():
    f = agent._framework
    assert f("node C:/app/node_modules/vite/bin/vite.js --port 5173",
             "node C:/nodejs/node_modules/npm/bin/npm-cli.js run dev", "node.exe") == "Vite"
    # Generic listener (python) -> fall back to the launcher's command.
    assert f("python", "uv run uvicorn main:app", "python") == "Uvicorn"
    assert f("python -m uvicorn main:app", "bash -c 'npm run dev; vite'", "python") == "Uvicorn"


class FakeProc:
    def __init__(self, name, cmdline, exe=""):
        self._n, self._c, self._e = name, cmdline, exe

    def name(self):
        return self._n

    def cmdline(self):
        return self._c

    def exe(self):
        return self._e


def test_launcher_names_cover_windows_and_retitled_processes():
    L = agent._is_launcher
    assert L(FakeProc("node.exe", [r"C:\Program Files\nodejs\node.exe",
                                   r"C:\Program Files\nodejs\node_modules\npm\bin\npm-cli.js", "run", "dev"]))
    assert L(FakeProc("npm run dev", ["npm run dev"], "/usr/bin/node"))
    assert L(FakeProc("cmd.exe", ["C:\\Windows\\system32\\cmd.exe", "/d", "/s", "/c", "vite"]))
    assert not L(FakeProc("cmd.exe", ["C:\\Windows\\system32\\cmd.exe"]))             # interactive cmd
    assert not L(FakeProc("powershell.exe", ["powershell.exe", "-NoExit", "-Command", "x"]))
    assert not L(FakeProc("pwsh.exe", ["pwsh.exe", "-NoLogo"]))
    assert not L(FakeProc("Code.exe", ["Code.exe"]))
    assert not L(FakeProc("WindowsTerminal.exe", ["WindowsTerminal.exe"]))


def test_gpu_readings(api, monkeypatch):
    csv = "0, NVIDIA GeForce RTX 4070, 97, 9100, 12282, 71, 180.52\n1, Tesla P4, [N/A], 10, 8192, 40, [N/A]\n"
    monkeypatch.setattr(agent, "find_nvidia_smi", lambda: sys.executable)
    monkeypatch.setattr(agent.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, csv, ""))
    status, data = api("GET", "/gpu")
    assert status == 200 and data["error"] is None
    assert api("GET", "/gpu", token=None)[0] == 401
    assert data["gpus"][0] == {"index": 0, "name": "NVIDIA GeForce RTX 4070", "utilization_percent": 97.0,
                               "memory_used_mb": 9100.0, "memory_total_mb": 12282.0, "temperature_c": 71.0, "power_w": 180.52}
    assert data["gpus"][1]["utilization_percent"] is None and data["gpus"][1]["memory_total_mb"] == 8192


def test_keep_awake(api, monkeypatch):
    monkeypatch.setattr(agent, "IS_WINDOWS", False)
    assert api("POST", "/awake") == (200, {"supported": False})
    assert api("POST", "/awake", token=None)[0] == 401
    import ctypes
    calls = []
    kernel32 = types.SimpleNamespace(SetThreadExecutionState=lambda flags: calls.append(flags) or 0x80000000)
    monkeypatch.setattr(ctypes, "windll", types.SimpleNamespace(kernel32=kernel32), raising=False)
    monkeypatch.setattr(agent, "IS_WINDOWS", True)
    assert agent.keep_awake() == {"supported": True} and calls == [1]


def test_gpu_missing_driver_is_explained(monkeypatch):
    monkeypatch.setattr(agent, "find_nvidia_smi", lambda: None)
    assert agent.read_gpus()["gpus"] == [] and "driver" in agent.read_gpus()["error"]

import json

import httpx
import pytest

from app.config import settings
from app.services import host_agent


@pytest.fixture
def agent(monkeypatch):
    """Installs a fake host agent; returns the list of requests it received."""
    class Seen(list):
        state = {"up": True}

    seen = Seen()
    state = seen.state

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if not state["up"]:
            raise httpx.ConnectError("refused", request=request)
        path = request.url.path
        if path == "/health":
            return httpx.Response(200, json={"status": "ok", "hostname": "DONNAS-PC", "platform": "Windows"})
        if path == "/servers":
            return httpx.Response(200, json={"servers": [{"pid": 42, "ports": [{"port": 5173}], "framework": "Vite"}]})
        if path == "/profiles" and request.method == "GET":
            return httpx.Response(200, json=[{"id": "p1", "name": "web", "running": False}])
        if path == "/profiles" and request.method == "POST":
            return httpx.Response(200, json={"id": "p2", **json.loads(request.content)})
        if path == "/servers/42/stop":
            return httpx.Response(200, json={"message": "Stopped process tree 42", "pids": [42, 43]})
        if path == "/servers/42/logs":
            return httpx.Response(200, text="VITE ready", headers={"Content-Type": "text/plain"})
        if path == "/profiles/p1/start":
            return httpx.Response(409, json={"detail": "web is already running"})
        return httpx.Response(404, json={"detail": "Not found"})

    monkeypatch.setattr(host_agent, "transport", httpx.MockTransport(handler))
    monkeypatch.setattr(settings, "host_agent_token", "secret")
    return seen


def test_list_includes_agent_status_servers_and_profiles(client, agent):
    data = client.get("/api/devservers").json()
    assert data["agent"]["reachable"] is True and data["agent"]["hostname"] == "DONNAS-PC"
    assert data["servers"][0]["framework"] == "Vite"
    assert data["profiles"][0]["name"] == "web"
    assert all(r.headers["authorization"] == "Bearer secret" for r in agent)


def test_list_passes_all_flag(client, agent):
    client.get("/api/devservers?all=true")
    servers_req = next(r for r in agent if r.url.path == "/servers")
    assert servers_req.url.params["all"] == "1"


def test_offline_agent_is_reported_not_raised(client, agent):
    agent.state["up"] = False
    res = client.get("/api/devservers")
    assert res.status_code == 200
    data = res.json()
    assert data["agent"]["reachable"] is False
    assert "start-homeorch.ps1" in data["agent"]["error"]
    assert data["servers"] == []
    # Actions surface a 502 with the same hint.
    res = client.post("/api/devservers/servers/42/stop")
    assert res.status_code == 502 and "host agent" in res.json()["detail"]


def test_stop_and_logs_are_proxied(client, agent):
    res = client.post("/api/devservers/servers/42/stop")
    assert res.status_code == 200 and res.json()["pids"] == [42, 43]
    res = client.get("/api/devservers/servers/42/logs?tail=50")
    assert res.text == "VITE ready"
    logs_req = next(r for r in agent if r.url.path == "/servers/42/logs")
    assert logs_req.url.params["tail"] == "50"


def test_agent_client_errors_pass_through(client, agent):
    res = client.post("/api/devservers/profiles/p1/start")
    assert res.status_code == 409 and "already running" in res.json()["detail"]
    assert client.post("/api/devservers/servers/42/explode").status_code == 400


def test_create_profile_validates_and_forwards(client, agent):
    assert client.post("/api/devservers/profiles", json={"name": "x"}).status_code == 422
    body = {"name": "api", "cwd": "C:\\Code\\api", "command": "uvicorn main:app --reload", "port": 8001}
    res = client.post("/api/devservers/profiles", json=body)
    assert res.status_code == 200 and res.json()["id"] == "p2"
    sent = json.loads(next(r for r in agent if r.method == "POST" and r.url.path == "/profiles").content)
    assert sent["command"] == body["command"] and sent["env"] == {}


def test_devservers_require_api_token(client, agent, monkeypatch):
    monkeypatch.setattr(settings, "api_token", "tok")
    assert client.get("/api/devservers").status_code == 401
    assert client.get("/api/devservers", headers={"Authorization": "Bearer tok"}).status_code == 200

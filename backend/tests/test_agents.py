"""Hermes Agent and Pi coding agent: catalog, config merging, stream parsing and the /api/agents routes."""
import json

import httpx
import pytest
import yaml

from app.models import LLMEndpoint, Node, ServiceAllocation
from app.services import agents
from app.services import executor as ex
from app.services.catalog import catalog_map, get_builtin_catalog
from app.services.compose_gen import RenderContext, generate_node_compose

CORE = Node(id="core", name="core", hostname="10.0.0.12", cpu_cores=8, ram_gb=16)
GPU = Node(id="gpu", name="gpu", hostname="10.0.0.10", cpu_cores=8, ram_gb=64)


def _ctx(placements, secrets=None):
    catalog = catalog_map(get_builtin_catalog())
    allocs = [ServiceAllocation(service_id=s, node_id=n, enabled=True) for s, n in placements.items()]
    return RenderContext(nodes=[CORE, GPU], allocations=allocs, catalog=catalog, secrets=secrets or {})


def _written(fake):
    """Files written inside containers: {container path: content}, from the staged uploads."""
    import re
    out = {}
    for c in fake.commands:
        m = re.search(r"cat > (\S+?)'? < (/tmp/homeorch-agent-[0-9a-f]+);", c)
        if m:
            out[m.group(1)] = fake.files[m.group(2)]
    return out


def _records(text):
    return [json.loads(line) for line in text.splitlines() if line.strip()]


# --- catalog / compose -------------------------------------------------------

def test_hermes_compose_uses_secret_refs_and_gateway_command():
    ctx = _ctx({"hermes-agent": "core"}, secrets={"hermes_api_key": "k" * 20, "hermes_dashboard_password": "pw"})
    compose, env, warnings = generate_node_compose(CORE, ctx)
    svc = yaml.safe_load(compose)["services"]["hermes-agent"]
    assert svc["command"] == ["gateway", "run"]
    assert svc["ports"] == ["8642:8642", "9119:9119"]
    assert "API_SERVER_KEY=${SECRET_HERMES_API_KEY}" in svc["environment"]
    assert "HERMES_DASHBOARD_BASIC_AUTH_PASSWORD=${SECRET_HERMES_DASHBOARD_PASSWORD}" in svc["environment"]
    assert "k" * 20 not in compose and "SECRET_HERMES_API_KEY=" + "k" * 20 in env
    assert svc["shm_size"] == "1g" and warnings == []


def test_pi_compose_installs_pi_and_has_no_ports():
    compose, _, _ = generate_node_compose(CORE, _ctx({"pi-agent": "core"}))
    svc = yaml.safe_load(compose)["services"]["pi-agent"]
    assert "ports" not in svc
    assert "@earendil-works/pi-coding-agent" in svc["command"][2]
    assert "./pi-agent/workspace:/workspace:rw" in svc["volumes"]


def test_list_agents_reports_placement_and_urls():
    found = {a.service_id: a for a in agents.list_agents(_ctx({"hermes-agent": "core"}))}
    assert found["hermes-agent"].placed and found["hermes-agent"].api_url == "http://10.0.0.12:8642"
    assert found["hermes-agent"].dashboard_url == "http://10.0.0.12:9119"
    assert not found["pi-agent"].placed and found["pi-agent"].api_url is None


def test_openai_base_url_from_the_agents_node():
    ctx = _ctx({"ollama": "gpu", "pi-agent": "gpu", "hermes-agent": "core"})
    ollama = LLMEndpoint(service_id="ollama", service_name="Ollama", api_kind="ollama",
                         node_id="gpu", node_name="gpu", base_url="http://10.0.0.10:11434")
    assert agents.openai_base_url(ctx, ollama, GPU) == "http://ollama:11434/v1"
    assert agents.openai_base_url(ctx, ollama, CORE) == "http://10.0.0.10:11434/v1"
    ext = LLMEndpoint(service_id="ext-1", service_name="desk", api_kind="llamacpp",
                      node_name="pc", base_url="http://192.168.1.50:8080/v1", external=True)
    assert agents.openai_base_url(ctx, ext, CORE) == "http://192.168.1.50:8080/v1"


# --- config merging ------------------------------------------------------------

def test_merge_pi_config_keeps_other_providers_and_settings():
    settings, models = agents.merge_pi_config(
        '{"defaultThinkingLevel": "low"}',
        '{"providers": {"ollama": {"baseUrl": "http://x/v1"}}}',
        "http://ollama:11434/v1", "qwen3:8b",
    )
    settings, models = json.loads(settings), json.loads(models)
    assert settings == {"defaultThinkingLevel": "low", "defaultProvider": "homeorch", "defaultModel": "qwen3:8b"}
    assert models["providers"]["ollama"] == {"baseUrl": "http://x/v1"}
    assert models["providers"]["homeorch"]["baseUrl"] == "http://ollama:11434/v1"
    assert models["providers"]["homeorch"]["models"] == [{"id": "qwen3:8b"}]


def test_merge_pi_config_refuses_broken_json():
    with pytest.raises(agents.AgentError):
        agents.merge_pi_config("{oops", "", "http://x/v1", "m")


def test_merge_hermes_config_replaces_only_the_model_block():
    original = "model:\n  default: anthropic/claude\n  provider: anthropic\n  max_tokens: 4096\nterminal:\n  backend: local\n"
    cfg = yaml.safe_load(agents.merge_hermes_config(original, "qwen3:8b", "custom", "http://10.0.0.10:11434/v1", "homeorch"))
    assert cfg["terminal"] == {"backend": "local"}
    assert cfg["model"] == {"default": "qwen3:8b", "provider": "custom", "max_tokens": 4096, "model": "qwen3:8b",
                            "base_url": "http://10.0.0.10:11434/v1", "api_key": "homeorch"}
    # Switching to a native cloud provider drops the custom endpoint and its key.
    cloud = yaml.safe_load(agents.merge_hermes_config(yaml.safe_dump(cfg), "anthropic/claude-sonnet-4.5", "anthropic"))
    assert cloud["model"] == {"default": "anthropic/claude-sonnet-4.5", "provider": "anthropic",
                              "max_tokens": 4096, "base_url": ""}
    assert yaml.safe_load(agents.merge_hermes_config("", "m"))["model"]["default"] == "m"


# --- stream parsing ------------------------------------------------------------

def test_hermes_stream_parser():
    parser = agents.HermesStreamParser()
    lines = [
        ": keepalive", "",
        'data: {"choices": [{"delta": {"role": "assistant"}}]}', "",
        "event: hermes.tool.progress", 'data: {"tool": "terminal", "preview": "ls -la"}', "",
        'data: {"choices": [{"delta": {"content": "Hel"}}]}', "",
        'data: {"choices": [{"delta": {"content": "lo"}}]}', "",
        "data: [DONE]", "",
    ]
    out = [json.loads(r) for line in lines for r in parser.feed(line)]
    assert out == [
        {"type": "tool", "name": "terminal", "detail": "ls -la"},
        {"type": "text", "text": "Hel"},
        {"type": "text", "text": "lo"},
    ]
    assert parser.done


def test_pi_stream_parser_text_tools_and_errors():
    parser = agents.PiStreamParser()
    lines = [
        '{"type":"session","version":3,"id":"x"}',
        '{"type":"message_update","assistantMessageEvent":{"type":"text_delta","delta":"Hi"}}',
        '{"type":"tool_execution_start","toolName":"bash","args":{"command":"ls -la"}}',
        '{"type":"tool_execution_end","toolName":"bash","isError":true,"result":{"content":[{"type":"text","text":"boom"}]}}',
        "Warning: something on stderr",
    ]
    out = [json.loads(r) for line in lines for r in parser.feed(line)]
    assert out == [
        {"type": "text", "text": "Hi"},
        {"type": "tool", "name": "bash", "detail": "ls -la"},
        {"type": "notice", "message": "bash failed: boom"},
    ]
    err = json.loads(parser.exit(1)[0])
    assert err["type"] == "error" and "something on stderr" in err["message"]

    model_error = agents.PiStreamParser()
    rec = model_error.feed('{"type":"message_end","message":{"role":"assistant","stopReason":"error","errorMessage":"No API key"}}')
    assert json.loads(rec[0]) == {"type": "error", "message": "No API key"}
    assert model_error.exit(1) == []  # already reported


def test_pi_command_quotes_the_message():
    cmd = agents.pi_command("pi-agent", "chat-1", "it's $HOME; rm -rf /")
    assert cmd == ("docker exec -w /workspace pi-agent pi --mode json --session-id chat-1 -- "
                   "'it'\"'\"'s $HOME; rm -rf /'")


# --- API -----------------------------------------------------------------------

def _place(client, service_id, node_id="node-local"):
    res = client.post("/api/services/allocations", json={"service_id": service_id, "node_id": node_id, "enabled": True})
    assert res.status_code == 200


def test_agents_list_and_unplaced_errors(client):
    listed = {a["service_id"]: a for a in client.get("/api/agents").json()}
    assert set(listed) == {"hermes-agent", "pi-agent"}
    assert not listed["pi-agent"]["placed"]
    res = client.post("/api/agents/pi-agent/chat", json={"message": "hi", "session_id": "chat-1"})
    assert res.status_code == 409 and "not placed" in res.json()["detail"]
    assert client.get("/api/agents/nope/status").status_code == 404
    assert client.post("/api/agents/pi-agent/chat", json={"message": "hi", "session_id": "-bad"}).status_code == 422


def test_pi_status_and_chat(client, fake_executor):
    _place(client, "pi-agent")
    sep = agents.SEPARATOR
    pi_out = "\n".join([
        '{"type":"message_update","assistantMessageEvent":{"type":"text_delta","delta":"Done."}}',
        '{"type":"agent_settled","aborted":false}',
    ])
    fake = fake_executor([
        (r"docker inspect", ex.CommandResult(0, f"running\n{sep}\npi 1.2.3\n{sep}\n"
                                                 '{"defaultProvider":"homeorch","defaultModel":"qwen3:8b"}\n'
                                                 f"{sep}\n" '{"providers":{"homeorch":{"baseUrl":"http://ollama:11434/v1"}}}', "")),
        (r"pi --mode json", ex.CommandResult(0, pi_out, "")),
        (r"cat /root/.pi/agent/settings.json", ex.CommandResult(
            0, '{"defaultProvider":"homeorch","defaultModel":"qwen3:8b"}', "")),
    ])
    status = client.get("/api/agents/pi-agent/status").json()
    assert status["healthy"] and status["version"] == "1.2.3" and status["container"] == "running"
    assert status["model"] == "qwen3:8b" and status["base_url"] == "http://ollama:11434/v1"

    res = client.post("/api/agents/pi-agent/chat", json={"message": "list files", "session_id": "chat-1"})
    assert _records(res.text) == [{"type": "text", "text": "Done."}, {"type": "done"}]
    # The saved model is passed every turn, so a resumed session can't keep an older one.
    assert any("--provider homeorch --model qwen3:8b --session-id chat-1 -- 'list files'" in c
               for c in fake.commands)
    assert not any("kill -INT" in c for c in fake.commands)


def test_pi_set_model_writes_config_in_container(client, fake_executor):
    _place(client, "pi-agent")
    ep = client.post("/api/llm/external", json={"name": "desk", "base_url": "http://192.168.1.50:8080",
                                               "api_kind": "llamacpp"}).json()
    fake = fake_executor([(r"cat /root/.pi/agent", ex.CommandResult(0, f"{{}}\n{agents.SEPARATOR}\n", ""))])
    res = client.put("/api/agents/pi-agent/model", json={"endpoint_id": ep["service_id"], "model": "qwen3:8b"})
    assert res.status_code == 200 and res.json()["base_url"] == "http://192.168.1.50:8080/v1"
    written = _written(fake)
    assert json.loads(written["/root/.pi/agent/models.json"])["providers"]["homeorch"]["baseUrl"] == \
        "http://192.168.1.50:8080/v1"
    assert json.loads(written["/root/.pi/agent/settings.json"])["defaultModel"] == "qwen3:8b"
    assert any(c.startswith("docker exec -i pi-agent sh -c ") and "rm -f /tmp/homeorch-agent-" in c
               for c in fake.commands)
    assert client.put("/api/agents/pi-agent/model", json={"endpoint_id": "nope", "model": "m"}).status_code == 404
    assert client.put("/api/agents/pi-agent/model", json={"endpoint_id": "x", "model": "a b"}).status_code == 422


@pytest.fixture
def fake_hermes(monkeypatch):
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        if req.url.path == "/health":
            return httpx.Response(200, json={"status": "ok", "version": "0.9.0"})
        if req.url.path == "/v1/chat/completions":
            if req.headers.get("authorization") != "Bearer " + seen_key[0]:
                return httpx.Response(401, json={"error": "bad key"})
            body = (
                'data: {"choices":[{"delta":{"content":"Hello"}}]}\n\n'
                'event: hermes.tool.progress\ndata: {"tool":"web_search","preview":"homelab"}\n\n'
                "data: [DONE]\n\n"
            )
            return httpx.Response(200, content=body.encode(), headers={"content-type": "text/event-stream"})
        return httpx.Response(404)

    seen_key = [""]
    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    return seen, seen_key


def test_hermes_status_chat_and_dashboard_login(client, fake_executor, fake_hermes):
    seen, seen_key = fake_hermes
    _place(client, "hermes-agent")
    fake_executor([(r"docker inspect", ex.CommandResult(
        0, f"running\n{agents.SEPARATOR}\nmodel:\n  provider: custom\n  model: qwen3:8b\n", ""))])
    status = client.get("/api/agents/hermes-agent/status").json()
    assert status["healthy"] and status["version"] == "0.9.0" and status["model"] == "qwen3:8b"

    login = client.get("/api/agents/hermes-agent/dashboard-login").json()
    assert login["username"] == "admin" and len(login["password"]) > 10
    assert login["url"].endswith(":9119")
    assert client.get("/api/agents/pi-agent/dashboard-login").status_code in (404, 409)

    # The key HomeOrch generated for the compose file is the one it sends.
    from app.services.compose_gen import secret_env_name
    env = client.get("/api/deploy/preview/node-local").json()["env_content"]
    seen_key[0] = next(line.split("=", 1)[1] for line in env.splitlines()
                       if line.startswith(secret_env_name("hermes_api_key") + "="))
    res = client.post("/api/agents/hermes-agent/chat", json={"message": "hi", "session_id": "chat-7"})
    assert _records(res.text) == [
        {"type": "text", "text": "Hello"},
        {"type": "tool", "name": "web_search", "detail": "homelab"},
        {"type": "done"},
    ]
    chat_req = next(r for r in seen if r.url.path == "/v1/chat/completions")
    assert chat_req.headers["x-hermes-session-id"] == "chat-7"
    assert json.loads(chat_req.content)["messages"] == [{"role": "user", "content": "hi"}]


def test_cloud_model_stores_key_as_secret_and_needs_redeploy(client, fake_executor):
    _place(client, "pi-agent")
    container_env = {"key": ""}
    fake = fake_executor([
        (r"cat /root/.pi/agent/settings.json", ex.CommandResult(0, '{"theme": "dark"}', "")),
        (r"printenv ANTHROPIC_API_KEY", lambda _: ex.CommandResult(0 if container_env["key"] else 1,
                                                                   container_env["key"], "")),
    ])
    body = {"provider": "anthropic", "model": "claude-sonnet-4-5"}
    first = client.put("/api/agents/pi-agent/cloud-model", json=body)
    assert first.status_code == 400 and "API key" in first.json()["detail"]

    res = client.put("/api/agents/pi-agent/cloud-model", json={**body, "api_key": "not-a-real-key"})
    assert res.status_code == 200 and res.json()["redeploy_node_id"] == "node-local"
    alloc = next(a for a in client.get("/api/services/allocations").json() if a["service_id"] == "pi-agent")
    assert alloc["env_overrides"]["ANTHROPIC_API_KEY"] == "{{secret:pi_agent_anthropic_api_key}}"
    # Pi gets the key from the environment, never from a file or a command line.
    assert not any("not-a-real-key" in content for content in _written(fake).values())
    assert not any("not-a-real-key" in c for c in fake.commands)

    preview = client.get("/api/deploy/preview/node-local").json()
    assert "ANTHROPIC_API_KEY=${SECRET_PI_AGENT_ANTHROPIC_API_KEY}" in preview["compose_yaml"]
    assert "SECRET_PI_AGENT_ANTHROPIC_API_KEY=not-a-real-key" in preview["env_content"]

    # Saving again before the container got the key (e.g. the deploy failed) still asks for a redeploy.
    retry = client.put("/api/agents/pi-agent/cloud-model", json=body)
    assert retry.status_code == 200 and retry.json()["redeploy_node_id"] == "node-local"

    # Once the container has the key, changing only the model needs no redeploy.
    container_env["key"] = "not-a-real-key"
    again = client.put("/api/agents/pi-agent/cloud-model", json={**body, "model": "claude-opus-4-1"})
    assert again.status_code == 200 and again.json()["redeploy_node_id"] is None
    assert client.put("/api/agents/pi-agent/cloud-model", json={**body, "provider": "nope"}).status_code == 422


def test_hermes_openai_key_uses_native_provider_from_env(client, fake_executor):
    _place(client, "hermes-agent")
    fake = fake_executor([(r"cat /opt/data/config.yaml", ex.CommandResult(0, "model: ''\n", ""))])
    res = client.put("/api/agents/hermes-agent/cloud-model",
                     json={"provider": "openai", "model": "gpt-5", "api_key": "also-not-a-real-key"})
    assert res.status_code == 200 and res.json()["redeploy_node_id"] == "node-local"
    cfg = yaml.safe_load(_written(fake)["/opt/data/config.yaml"])
    assert cfg["model"]["provider"] == "openai-api" and cfg["model"]["default"] == "gpt-5"
    # Hermes reads OPENAI_API_KEY itself, so the key stays out of config.yaml.
    assert "api_key" not in cfg["model"]
    preview = client.get("/api/deploy/preview/node-local").json()
    assert "OPENAI_API_KEY=${SECRET_HERMES_AGENT_OPENAI_API_KEY}" in preview["compose_yaml"]


def test_hermes_gemini_custom_provider_gets_key_in_config(client, fake_executor):
    _place(client, "hermes-agent")
    fake = fake_executor([(r"cat /opt/data/config.yaml", ex.CommandResult(0, "model: ''\n", ""))])
    res = client.put("/api/agents/hermes-agent/cloud-model",
                     json={"provider": "gemini", "model": "gemini-2.5-pro", "api_key": "also-not-a-real-key"})
    assert res.status_code == 200
    cfg = yaml.safe_load(_written(fake)["/opt/data/config.yaml"])
    assert cfg["model"]["provider"] == "custom" and cfg["model"]["api_key"] == "also-not-a-real-key"
    assert cfg["model"]["base_url"].startswith("https://generativelanguage.googleapis.com")


def test_chatgpt_login_streams_hermes_output(client, fake_executor):
    _place(client, "hermes-agent")
    printed = "\x1b[1mOpen https://auth.openai.com/codex/device\x1b[0m\r\nand enter code ABCD-1234\n\nLogged in.\n"
    fake = fake_executor([(r"hermes auth add openai-codex", ex.CommandResult(0, printed, ""))])
    res = client.post("/api/agents/hermes-agent/chatgpt-login")
    assert res.status_code == 200
    records = _records(res.text)
    assert records[:3] == [
        {"type": "output", "text": "Open https://auth.openai.com/codex/device"},
        {"type": "output", "text": "and enter code ABCD-1234"},
        {"type": "output", "text": "Logged in."},
    ]
    assert records[-1]["type"] == "done"
    login = next(c for c in fake.commands if "auth add" in c)
    assert "PYTHONUNBUFFERED=1" in login and "hermes-agent" in login

    fake_executor([(r"hermes auth add", ex.CommandResult(1, "Login failed\n", ""))])
    failed = _records(client.post("/api/agents/hermes-agent/chatgpt-login").text)
    assert failed[-1]["type"] == "error" and "exit code 1" in failed[-1]["message"]

    _place(client, "pi-agent")
    assert client.post("/api/agents/pi-agent/chatgpt-login").status_code == 404


def test_chatgpt_status_and_model(client, fake_executor, fake_hermes):
    _place(client, "hermes-agent")
    signed_in = {"count": "0"}
    fake = fake_executor([
        (r"docker inspect", lambda _: ex.CommandResult(
            0, f"running\n{agents.SEPARATOR}\nmodel: ''\n{agents.SEPARATOR}\n{signed_in['count']}\n", "")),
        (r"grep -c openai-codex", lambda _: ex.CommandResult(0 if signed_in["count"] != "0" else 1,
                                                             signed_in["count"], "")),
        (r"cat /opt/data/config.yaml", ex.CommandResult(0, "model:\n  provider: openrouter\n  default: x\n", "")),
    ])
    assert client.get("/api/agents/hermes-agent/status").json()["chatgpt_signed_in"] is False
    early = client.put("/api/agents/hermes-agent/chatgpt-model", json={"model": "gpt-5.1-codex"})
    assert early.status_code == 409 and "Sign in" in early.json()["detail"]

    signed_in["count"] = "1"
    assert client.get("/api/agents/hermes-agent/status").json()["chatgpt_signed_in"] is True
    res = client.put("/api/agents/hermes-agent/chatgpt-model", json={"model": "gpt-5.1-codex"})
    assert res.status_code == 200
    cfg = yaml.safe_load(_written(fake)["/opt/data/config.yaml"])
    assert cfg["model"]["provider"] == "openai-codex" and cfg["model"]["default"] == "gpt-5.1-codex"
    assert any(c.startswith("docker restart") for c in fake.commands)


def test_large_hermes_config_never_goes_on_the_command_line(client, fake_executor):
    """Hermes' config.yaml can be bigger than the kernel's 128 KB per-argument limit."""
    _place(client, "hermes-agent")
    big = "model: ''\nnotes: |\n" + "".join(f"  line {i} {'x' * 80}\n" for i in range(3000))
    fake = fake_executor([(r"cat /opt/data/config.yaml", ex.CommandResult(0, big, ""))])
    res = client.put("/api/agents/hermes-agent/cloud-model",
                     json={"provider": "openrouter", "model": "anthropic/claude-sonnet-4.5", "api_key": "fake"})
    assert res.status_code == 200
    assert len(big) > 200_000 and max(len(c) for c in fake.commands) < 1000
    written = _written(fake)
    assert written["/opt/data/config.yaml.homeorch-bak"] == big
    assert yaml.safe_load(written["/opt/data/config.yaml"])["model"]["provider"] == "openrouter"

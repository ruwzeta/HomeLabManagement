"""
AI agents deployed from the catalog and driven by HomeOrch: Hermes Agent and the Pi coding agent.

Hermes runs its own gateway, so HomeOrch calls its OpenAI-compatible API with the
generated API key and keeps each chat in a Hermes session (``X-Hermes-Session-Id``).

Pi has no server. Its container only holds the installed CLI, the config folder and
a workspace; HomeOrch runs ``pi --mode json`` inside it over the node's executor,
one process per message, and continues the chat through ``--session-id``.

Both are pointed at a model by writing their own config files inside the container:
Hermes' ``config.yaml`` (``model:`` block, provider ``custom``) and Pi's
``models.json`` + ``settings.json`` (a provider called ``homeorch``).

Chats stream to the browser as NDJSON records:
``{"type": "text", "text": ...}``, ``{"type": "tool", "name": ..., "detail": ...}``,
``{"type": "notice", "message": ...}``, ``{"type": "error", "message": ...}`` and a final
``{"type": "done"}``.
"""
import json
import re
import shlex
import threading
import uuid
from collections import deque
from typing import Any, AsyncIterator, Dict, Iterator, List, Optional, Tuple

import httpx
import yaml

from app.models import AgentInfo, AgentKind, AgentStatus, LLMEndpoint, Node
from app.services import executor as ex
from app.services.compose_gen import RenderContext, host_port_for, resolve_service_endpoint

AGENTS: Dict[str, AgentKind] = {"hermes-agent": "hermes", "pi-agent": "pi"}

HERMES_API_PORT = 8642
HERMES_DASHBOARD_PORT = 9119
HERMES_API_KEY_SECRET = "hermes_api_key"
HERMES_DASHBOARD_SECRET = "hermes_dashboard_password"
HERMES_DASHBOARD_USER = "admin"
HERMES_CONFIG = "/opt/data/config.yaml"
HERMES_MODEL_NAME = "hermes-agent"
# Hermes' ChatGPT sign-in: an OAuth device-code login whose token Hermes keeps in auth.json.
HERMES_AUTH = "/opt/data/auth.json"
CHATGPT_PROVIDER = "openai-codex"

PI_AGENT_DIR = "/root/.pi/agent"
PI_WORKSPACE = "/workspace"
# The provider name HomeOrch writes into Pi's models.json.
PROVIDER_NAME = "homeorch"

HTTP_TIMEOUT = httpx.Timeout(10.0)
# Agent turns can run tools for minutes; Hermes sends keepalives every 10 s.
CHAT_TIMEOUT = httpx.Timeout(10.0, read=300.0)
SEPARATOR = "<<<homeorch-agent>>>"
MAX_DETAIL = 300


# Cloud providers: the env var both agents read the key from, Pi's provider id, and Hermes'
# `model:` settings. Hermes has native providers for Anthropic, OpenAI (`openai-api`, which
# reads OPENAI_API_KEY) and OpenRouter; Gemini goes through its custom OpenAI-compatible
# provider, which takes the key in config.yaml.
CLOUD_PROVIDERS: Dict[str, Dict[str, Any]] = {
    "anthropic": {"label": "Anthropic", "env": "ANTHROPIC_API_KEY", "pi": "anthropic",
                  "hermes": {"provider": "anthropic"}},
    "openrouter": {"label": "OpenRouter", "env": "OPENROUTER_API_KEY", "pi": "openrouter",
                   "hermes": {"provider": "openrouter"}},
    "openai": {"label": "OpenAI", "env": "OPENAI_API_KEY", "pi": "openai",
               "hermes": {"provider": "openai-api"}},
    "gemini": {"label": "Google Gemini", "env": "GEMINI_API_KEY", "pi": "google",
               "hermes": {"provider": "custom", "base_url": "https://generativelanguage.googleapis.com/v1beta/openai"}},
}


def cloud_secret_name(service_id: str, provider: str) -> str:
    """Each agent keeps its own key, so replacing one never leaves the other with a stale copy."""
    return f"{service_id.replace('-', '_')}_{provider}_api_key"


def cloud_env_value(service_id: str, provider: str) -> str:
    return "{{secret:" + cloud_secret_name(service_id, provider) + "}}"


class AgentError(Exception):
    def __init__(self, detail: str, status_code: int = 400):
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


def event(kind: str, **fields: Any) -> str:
    return json.dumps({"type": kind, **fields}) + "\n"


def _short(text: Any, limit: int = MAX_DETAIL) -> str:
    text = text if isinstance(text, str) else json.dumps(text)
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


# ---------------------------------------------------------------------------
# Placement
# ---------------------------------------------------------------------------

def list_agents(ctx: RenderContext) -> List[AgentInfo]:
    agents = []
    nodes = ctx.node_map
    for service_id, kind in AGENTS.items():
        svc = ctx.catalog.get(service_id)
        if not svc:
            continue
        info = AgentInfo(service_id=service_id, name=svc.name, kind=kind)
        alloc = ctx.active_allocations.get(service_id)
        if alloc and alloc.node_id in nodes:
            node = nodes[alloc.node_id]
            info.placed = True
            info.node_id = node.id
            info.node_name = node.name
            if kind == "hermes":
                api_port = host_port_for(svc, alloc, HERMES_API_PORT)
                dash_port = host_port_for(svc, alloc, HERMES_DASHBOARD_PORT)
                info.api_url = f"http://{node.hostname}:{api_port}" if api_port else None
                info.dashboard_url = f"http://{node.hostname}:{dash_port}" if dash_port else None
        agents.append(info)
    return agents


def placed_agent(ctx: RenderContext, service_id: str) -> Tuple[AgentInfo, Node]:
    if service_id not in AGENTS:
        raise AgentError(f"Unknown agent '{service_id}'", 404)
    for info in list_agents(ctx):
        if info.service_id == service_id:
            if not info.placed:
                raise AgentError(f"{info.name} is not placed on a node yet. Place it and deploy it first.", 409)
            return info, ctx.node_map[info.node_id]  # type: ignore[index]
    raise AgentError(f"Unknown agent '{service_id}'", 404)


def openai_base_url(ctx: RenderContext, endpoint: LLMEndpoint, agent_node: Node) -> str:
    """The endpoint's OpenAI-compatible base URL as seen from inside the agent's container."""
    if not endpoint.external and endpoint.service_id in ctx.active_allocations:
        host, port, _ = resolve_service_endpoint(ctx, endpoint.service_id, agent_node)
        url = f"http://{host}:{port}" if port else f"http://{host}"
    else:
        url = endpoint.base_url
    url = url.rstrip("/")
    return url if url.endswith("/v1") else f"{url}/v1"


def _sections(output: str, count: int) -> List[str]:
    parts = output.split(SEPARATOR + "\n")
    parts += [""] * (count - len(parts))
    return [p.strip() for p in parts[:count]]


def _container_state(raw: str) -> Optional[str]:
    raw = raw.strip()
    return raw if raw and raw != "missing" else None


# ---------------------------------------------------------------------------
# Status
# ---------------------------------------------------------------------------

def _hermes_model(config_text: str) -> Dict[str, Optional[str]]:
    try:
        cfg = yaml.safe_load(config_text) if config_text else None
    except yaml.YAMLError:
        return {}
    model = cfg.get("model") if isinstance(cfg, dict) else None
    if isinstance(model, str):
        return {"model": model}
    if isinstance(model, dict):
        return {
            "provider": model.get("provider"),
            "model": model.get("default") or model.get("model"),
            "base_url": model.get("base_url"),
        }
    return {}


def _pi_model(settings_text: str, models_text: str) -> Dict[str, Optional[str]]:
    try:
        settings = json.loads(settings_text) if settings_text else {}
    except ValueError:
        settings = {}
    try:
        models = json.loads(models_text) if models_text else {}
    except ValueError:
        models = {}
    provider = settings.get("defaultProvider") if isinstance(settings, dict) else None
    model = settings.get("defaultModel") if isinstance(settings, dict) else None
    base_url = None
    providers = models.get("providers") if isinstance(models, dict) else None
    if provider and isinstance(providers, dict) and isinstance(providers.get(provider), dict):
        base_url = providers[provider].get("baseUrl")
    return {"provider": provider, "model": model, "base_url": base_url}


def _status_script(service_id: str, kind: AgentKind) -> str:
    name = shlex.quote(service_id)
    sep = f"echo {shlex.quote(SEPARATOR)}"
    inspect = f"docker inspect -f '{{{{.State.Status}}}}' {name} 2>/dev/null || echo missing"
    if kind == "hermes":
        return (
            f"{inspect}; {sep}; docker exec {name} cat {HERMES_CONFIG} 2>/dev/null; {sep}; "
            f"docker exec {name} grep -c {CHATGPT_PROVIDER} {HERMES_AUTH} 2>/dev/null"
        )
    return (
        f"{inspect}; {sep}; docker exec {name} pi --version 2>&1; {sep}; "
        f"docker exec {name} cat {PI_AGENT_DIR}/settings.json 2>/dev/null; {sep}; "
        f"docker exec {name} cat {PI_AGENT_DIR}/models.json 2>/dev/null"
    )


def _apply(status: AgentStatus, values: Dict[str, Optional[str]]) -> None:
    for key, value in values.items():
        if value:
            setattr(status, key, str(value))


def read_status(node: Node, service_id: str) -> AgentStatus:
    """Container state and configured model, read over the node's executor (blocking)."""
    kind = AGENTS[service_id]
    with ex.get_executor(node) as executor:
        out = executor.run(_status_script(service_id, kind), timeout=30).stdout
    status = AgentStatus(service_id=service_id)
    if kind == "hermes":
        state, config, chatgpt = _sections(out, 3)
        status.container = _container_state(state)
        _apply(status, _hermes_model(config))
        status.chatgpt_signed_in = chatgpt.strip().isdigit() and int(chatgpt.strip()) > 0
        return status
    state, version, settings, models = _sections(out, 4)
    status.container = _container_state(state)
    _apply(status, _pi_model(settings, models))
    if status.container != "running":
        status.detail = "The container is not running." if status.container else "Not deployed yet."
    elif version and version.split()[-1][:1].isdigit():
        status.version = version.split()[-1]
        status.healthy = True
    else:
        status.detail = "Pi is still installing (first start takes a minute or two)."
    return status


async def hermes_health(info: AgentInfo, status: AgentStatus) -> AgentStatus:
    if status.container != "running":
        status.detail = "The container is not running." if status.container else "Not deployed yet."
        return status
    if not info.api_url:
        status.detail = "The API port is not published."
        return status
    try:
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
            res = await client.get(f"{info.api_url}/health")
    except httpx.HTTPError as e:
        status.detail = f"The gateway is not answering at {info.api_url}: {e or type(e).__name__}"
        return status
    status.healthy = res.status_code < 400
    if not status.healthy:
        status.detail = f"Health check answered {res.status_code}"
    try:
        body = res.json()
        if isinstance(body, dict) and body.get("version"):
            status.version = str(body["version"])
    except ValueError:
        pass
    return status


# ---------------------------------------------------------------------------
# Model configuration
# ---------------------------------------------------------------------------

def write_container_files(executor: ex.Executor, service_id: str, files: Dict[str, str]) -> None:
    """Writes files inside the agent's container.

    The content never goes on a command line: Hermes' config.yaml can exceed the kernel's
    per-argument limit ("Argument list too long"). Each file is staged on the node with
    the executor (SFTP or a local write, mode 600 because it may hold a key), then piped
    into the container, so the file keeps the owner the container's user gives it.
    """
    for path, content in files.items():
        staged = f"/tmp/homeorch-agent-{uuid.uuid4().hex}"
        executor.write_file(staged, content, 0o600)
        folder = path.rsplit("/", 1)[0]
        inner = f"mkdir -p {shlex.quote(folder)} && cat > {shlex.quote(path)}"
        result = executor.run(
            f"docker exec -i {shlex.quote(service_id)} sh -c {shlex.quote(inner)} < {staged}; "
            f"rc=$?; rm -f {staged}; exit $rc",
            timeout=30,
        )
        if not result.ok:
            raise AgentError(f"Could not write {path} in {service_id}: {(result.stderr or result.stdout).strip()}")


def merge_pi_config(settings_text: str, models_text: str, base_url: str, model: str) -> Tuple[str, str]:
    try:
        settings = json.loads(settings_text) if settings_text.strip() else {}
        models = json.loads(models_text) if models_text.strip() else {}
    except ValueError as e:
        raise AgentError(f"Pi's existing settings.json or models.json is not valid JSON ({e}); fix it first.")
    if not isinstance(settings, dict) or not isinstance(models, dict):
        raise AgentError("Pi's existing settings.json or models.json is not a JSON object; fix it first.")
    providers = models.setdefault("providers", {})
    if not isinstance(providers, dict):
        raise AgentError("Pi's models.json has a 'providers' value that is not an object; fix it first.")
    models.setdefault("$schema", "https://pi.dev/schemas/models.schema.json")
    providers[PROVIDER_NAME] = {
        "baseUrl": base_url,
        "api": "openai-completions",
        # Local servers ignore the key, but Pi only offers models whose provider has one.
        "apiKey": "homeorch",
        "models": [{"id": model}],
    }
    settings["defaultProvider"] = PROVIDER_NAME
    settings["defaultModel"] = model
    return json.dumps(settings, indent=2) + "\n", json.dumps(models, indent=2) + "\n"


def merge_hermes_config(config_text: str, model: str, provider: str = "custom",
                        base_url: Optional[str] = None, api_key: Optional[str] = None) -> str:
    """Sets Hermes' main model. Other config.yaml sections, and other keys of `model:`, are kept."""
    try:
        cfg = yaml.safe_load(config_text) if config_text.strip() else {}
    except yaml.YAMLError as e:
        raise AgentError(f"Hermes' config.yaml could not be parsed ({e}); fix it first.")
    if cfg is None:
        cfg = {}
    if not isinstance(cfg, dict):
        raise AgentError("Hermes' config.yaml is not a mapping; fix it first.")
    block = cfg.get("model") if isinstance(cfg.get("model"), dict) else {}
    for key in ("model", "base_url", "api_key"):
        block.pop(key, None)
    # `default` is Hermes' own key; `model` is what its Docker docs show for custom endpoints.
    block.update({"provider": provider, "default": model})
    if provider == "custom":
        block["model"] = model
    block["base_url"] = base_url or ""
    if api_key:
        block["api_key"] = api_key
    cfg["model"] = block
    return yaml.safe_dump(cfg, sort_keys=False, allow_unicode=True)


def set_model(node: Node, service_id: str, base_url: str, model: str) -> str:
    """Writes the agent's model config inside its container (blocking). Returns a message."""
    kind = AGENTS[service_id]
    name = shlex.quote(service_id)
    with ex.get_executor(node) as executor:
        if kind == "pi":
            read = executor.run(
                f"docker exec {name} cat {PI_AGENT_DIR}/settings.json 2>/dev/null; echo {shlex.quote(SEPARATOR)}; "
                f"docker exec {name} cat {PI_AGENT_DIR}/models.json 2>/dev/null",
                timeout=30,
            )
            settings_text, models_text = _sections(read.stdout, 2)
            settings, models = merge_pi_config(settings_text, models_text, base_url, model)
            write_container_files(executor, service_id, {
                f"{PI_AGENT_DIR}/settings.json": settings,
                f"{PI_AGENT_DIR}/models.json": models,
            })
            return f"Pi now uses {model} at {base_url}."

        read = executor.run(f"docker exec {name} cat {HERMES_CONFIG} 2>/dev/null", timeout=30)
        config = merge_hermes_config(read.stdout if read.ok else "", model, "custom", base_url, "homeorch")
        files = {HERMES_CONFIG: config}
        if read.ok and read.stdout.strip():
            files[HERMES_CONFIG + ".homeorch-bak"] = read.stdout
        write_container_files(executor, service_id, files)
        restart = executor.run(f"docker restart {name}", timeout=120)
        if not restart.ok:
            raise AgentError(f"Saved the model, but restarting Hermes failed: {(restart.stderr or restart.stdout).strip()}")
        return f"Hermes now uses {model} at {base_url}. It restarted to pick it up."


def set_cloud_model(node: Node, service_id: str, provider: str, model: str, api_key: str) -> bool:
    """Writes the agent's model config for a cloud provider (blocking).

    The key itself reaches the container as an environment variable on the next deploy;
    only Hermes' custom provider (Gemini) also needs it in config.yaml.
    Returns True when the running container already has this key in its environment.
    """
    spec = CLOUD_PROVIDERS[provider]
    kind = AGENTS[service_id]
    name = shlex.quote(service_id)
    with ex.get_executor(node) as executor:
        if kind == "pi":
            read = executor.run(f"docker exec {name} cat {PI_AGENT_DIR}/settings.json 2>/dev/null", timeout=30)
            try:
                settings = json.loads(read.stdout) if read.ok and read.stdout.strip() else {}
            except ValueError as e:
                raise AgentError(f"Pi's settings.json is not valid JSON ({e}); fix it first.")
            if not isinstance(settings, dict):
                raise AgentError("Pi's settings.json is not a JSON object; fix it first.")
            settings.update({"defaultProvider": spec["pi"], "defaultModel": model})
            files = {f"{PI_AGENT_DIR}/settings.json": json.dumps(settings, indent=2) + "\n"}
        else:
            read = executor.run(f"docker exec {name} cat {HERMES_CONFIG} 2>/dev/null", timeout=30)
            hermes = spec["hermes"]
            custom = hermes["provider"] == "custom"
            files = {HERMES_CONFIG: merge_hermes_config(
                read.stdout if read.ok else "", model, hermes["provider"],
                hermes.get("base_url"), api_key if custom else None,
            )}
            if read.ok and read.stdout.strip():
                files[HERMES_CONFIG + ".homeorch-bak"] = read.stdout
        write_container_files(executor, service_id, files)
        # Ask the container itself, so a deploy that failed earlier is retried rather than assumed.
        env = executor.run(f"docker exec {name} printenv {spec['env']}", timeout=30)
        return env.ok and env.stdout.strip() == api_key


# ---------------------------------------------------------------------------
# ChatGPT sign-in (Hermes' openai-codex provider)
# ---------------------------------------------------------------------------

ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07]*\x07|\r")


def chatgpt_login_command(service_id: str) -> str:
    """`hermes auth add openai-codex` with its device-code flow (the default; it needs no browser
    in the container). Unbuffered and colourless, so the URL and code show up as they print."""
    return (
        f"docker exec -e PYTHONUNBUFFERED=1 -e NO_COLOR=1 -e TERM=dumb {shlex.quote(service_id)} "
        f"hermes auth add {CHATGPT_PROVIDER} < /dev/null"
    )


def chatgpt_login_abort_command(service_id: str) -> str:
    """Stops a sign-in the browser walked away from. Scans /proc in case the image has no pkill."""
    pattern = f"auth add {CHATGPT_PROVIDER}"
    script = (
        "for p in /proc/[0-9]*; do pid=${p#/proc/}; [ \"$pid\" = \"$$\" ] && continue; "
        f"tr '\\0' ' ' < $p/cmdline 2>/dev/null | grep -qF -- {shlex.quote(pattern)} && kill $pid; "
        "done; true"
    )
    return f"docker exec {shlex.quote(service_id)} sh -c {shlex.quote(script)}"


def chatgpt_login(node: Node, service_id: str, stop: threading.Event) -> Iterator[str]:
    """Runs Hermes' ChatGPT login and relays what it prints (the sign-in URL and code), blocking.

    Hermes' printed wording isn't documented, so lines are passed on as they are rather than parsed.
    """
    finished = False
    try:
        executor = ex.get_executor(node)
    except ex.ExecutorError as e:
        yield event("error", message=f"Could not reach {node.name}: {e}")
        return
    try:
        with executor:
            for line in executor.stream(chatgpt_login_command(service_id), stop=stop):
                code = ex.parse_exit_marker(line)
                if code is not None:
                    finished = True
                    if code == 0:
                        yield event("done", message="Signed in to ChatGPT. Pick a model and press Use model.")
                    else:
                        yield event("error", message=f"Hermes' sign-in stopped (exit code {code}). See the output above.")
                    break
                text = ANSI.sub("", line).rstrip()
                if text.strip():
                    yield event("output", text=text)
    except Exception as e:  # noqa: BLE001 - the response has started; report it in the stream
        yield event("error", message=f"Lost the connection to {node.name}: {e}")
    finally:
        if not finished:
            try:
                with ex.get_executor(node) as executor:
                    executor.run(chatgpt_login_abort_command(service_id), timeout=15)
            except Exception:  # noqa: BLE001 - best effort
                pass


def set_chatgpt_model(node: Node, service_id: str, model: str) -> str:
    """Points Hermes at its openai-codex provider (the signed-in ChatGPT account) and restarts it."""
    name = shlex.quote(service_id)
    with ex.get_executor(node) as executor:
        signed_in = executor.run(f"docker exec {name} grep -c {CHATGPT_PROVIDER} {HERMES_AUTH}", timeout=30)
        if not signed_in.ok:
            raise AgentError("Hermes isn't signed in to ChatGPT yet. Press Sign in with ChatGPT first.", 409)
        read = executor.run(f"docker exec {name} cat {HERMES_CONFIG} 2>/dev/null", timeout=30)
        files = {HERMES_CONFIG: merge_hermes_config(read.stdout if read.ok else "", model, CHATGPT_PROVIDER)}
        if read.ok and read.stdout.strip():
            files[HERMES_CONFIG + ".homeorch-bak"] = read.stdout
        write_container_files(executor, service_id, files)
        restart = executor.run(f"docker restart {name}", timeout=120)
        if not restart.ok:
            raise AgentError(f"Saved the model, but restarting Hermes failed: {(restart.stderr or restart.stdout).strip()}")
    return f"Hermes now uses {model} with your ChatGPT account. It restarted to pick it up."


# ---------------------------------------------------------------------------
# Chat: Hermes
# ---------------------------------------------------------------------------

class HermesStreamParser:
    """Turns the gateway's Server-Sent Events into chat records."""

    def __init__(self) -> None:
        self.event_name: Optional[str] = None
        self.data: List[str] = []
        self.done = False

    def feed(self, line: str) -> List[str]:
        line = line.rstrip("\r")
        if line.startswith(":"):
            return []  # keepalive comment
        if line == "":
            return self._dispatch()
        field, _, value = line.partition(":")
        value = value[1:] if value.startswith(" ") else value
        if field == "event":
            self.event_name = value
        elif field == "data":
            self.data.append(value)
        return []

    def finish(self) -> List[str]:
        return self._dispatch()

    def _dispatch(self) -> List[str]:
        name, data = self.event_name, "\n".join(self.data)
        self.event_name, self.data = None, []
        if not data:
            return []
        if data.strip() == "[DONE]":
            self.done = True
            return []
        try:
            payload = json.loads(data)
        except ValueError:
            return []
        if not isinstance(payload, dict):
            return []
        if name == "hermes.tool.progress":
            tool = payload.get("tool") or payload.get("name") or payload.get("tool_name") or "tool"
            detail = payload.get("preview") or payload.get("message") or payload.get("label") or payload.get("args")
            return [event("tool", name=str(tool), detail=_short(detail) if detail else "")]
        if payload.get("error"):
            err = payload["error"]
            message = err.get("message") if isinstance(err, dict) else err
            return [event("error", message=_short(message, 1000))]
        records = []
        for choice in payload.get("choices") or []:
            delta = (choice or {}).get("delta") or {}
            if delta.get("content"):
                records.append(event("text", text=delta["content"]))
        return records


async def hermes_chat(api_url: str, api_key: str, session_id: str, message: str) -> AsyncIterator[str]:
    headers = {"Authorization": f"Bearer {api_key}", "X-Hermes-Session-Id": session_id}
    body = {"model": HERMES_MODEL_NAME, "stream": True, "messages": [{"role": "user", "content": message}]}
    parser = HermesStreamParser()
    try:
        async with httpx.AsyncClient(timeout=CHAT_TIMEOUT) as client:
            async with client.stream("POST", f"{api_url}/v1/chat/completions", headers=headers, json=body) as res:
                if res.status_code >= 400:
                    text = (await res.aread()).decode(errors="replace")
                    hint = " Check that HomeOrch deployed it with its API key." if res.status_code == 401 else ""
                    yield event("error", message=f"Hermes answered {res.status_code}: {_short(text, 500)}{hint}")
                    return
                async for line in res.aiter_lines():
                    for record in parser.feed(line):
                        yield record
                for record in parser.finish():
                    yield record
    except httpx.HTTPError as e:
        yield event("error", message=f"Lost the connection to Hermes at {api_url}: {e or type(e).__name__}")
        return
    yield event("done")


# ---------------------------------------------------------------------------
# Chat: Pi
# ---------------------------------------------------------------------------

def _tool_detail(args: Any) -> str:
    if isinstance(args, dict):
        for key in ("command", "path", "file_path", "pattern", "query"):
            if args.get(key):
                return _short(args[key])
    return _short(args) if args else ""


class PiStreamParser:
    """Turns `pi --mode json` output (with stderr mixed in) into chat records."""

    def __init__(self) -> None:
        self.diagnostics: deque = deque(maxlen=15)
        self.error_seen = False

    def feed(self, line: str) -> List[str]:
        text = line.strip()
        if not text:
            return []
        try:
            record = json.loads(text)
        except ValueError:
            record = None
        if not isinstance(record, dict) or "type" not in record:
            self.diagnostics.append(text)
            return []
        kind = record["type"]
        if kind == "message_update":
            update = record.get("assistantMessageEvent") or {}
            if update.get("type") == "text_delta" and update.get("delta"):
                return [event("text", text=update["delta"])]
            return []
        if kind == "tool_execution_start":
            return [event("tool", name=str(record.get("toolName") or "tool"), detail=_tool_detail(record.get("args")))]
        if kind == "tool_execution_end" and record.get("isError"):
            content = ((record.get("result") or {}).get("content") or [{}])
            detail = content[0].get("text", "") if content and isinstance(content[0], dict) else ""
            return [event("notice", message=f"{record.get('toolName') or 'Tool'} failed: {_short(detail)}")]
        if kind == "auto_retry_start":
            return [event("notice", message=f"Retrying ({_short(record.get('errorMessage') or 'error')})")]
        if kind == "message_end":
            message = record.get("message") or {}
            if message.get("role") == "assistant" and message.get("stopReason") == "error":
                self.error_seen = True
                return [event("error", message=_short(message.get("errorMessage") or "The model call failed.", 1000))]
        return []

    def exit(self, code: int) -> List[str]:
        if code == 0 or self.error_seen:
            return []
        tail = " / ".join(self.diagnostics) or f"exit code {code}"
        if "is not running" in tail or "No such container" in tail:
            tail += " (deploy the Pi agent and wait for it to finish installing)"
        elif "executable file not found" in tail or "pi: not found" in tail:
            tail = "Pi is still installing in the container. Try again in a minute."
        return [event("error", message=_short(tail, 1000))]


def pi_command(service_id: str, session_id: str, message: str,
               provider: Optional[str] = None, model: Optional[str] = None) -> str:
    # A resumed session restores the model it last used, so pass the chosen one every turn.
    selected = f"--provider {shlex.quote(provider)} --model {shlex.quote(model)} " if provider and model else ""
    return (
        f"docker exec -w {PI_WORKSPACE} {shlex.quote(service_id)} "
        f"pi --mode json {selected}--session-id {shlex.quote(session_id)} -- {shlex.quote(message)}"
    )


def pi_selected_model(executor: ex.Executor, service_id: str) -> Tuple[Optional[str], Optional[str]]:
    """The provider and model saved in Pi's settings.json (what the Agents tab shows)."""
    read = executor.run(f"docker exec {shlex.quote(service_id)} cat {PI_AGENT_DIR}/settings.json 2>/dev/null", timeout=30)
    selected = _pi_model(read.stdout if read.ok else "", "")
    return selected.get("provider"), selected.get("model")


def pi_abort_command(service_id: str, session_id: str) -> str:
    """Interrupts the Pi process of one chat. Scans /proc because the slim image has no pkill."""
    pattern = f"--session-id {session_id} "
    script = (
        "for p in /proc/[0-9]*; do pid=${p#/proc/}; [ \"$pid\" = \"$$\" ] && continue; "
        f"tr '\\0' ' ' < $p/cmdline 2>/dev/null | grep -qF -- {shlex.quote(pattern)} && kill -INT $pid; "
        "done; true"
    )
    return f"docker exec {shlex.quote(service_id)} sh -c {shlex.quote(script)}"


def pi_chat(node: Node, service_id: str, session_id: str, message: str, stop: threading.Event) -> Iterator[str]:
    """Runs one Pi turn in the container and yields chat records (blocking)."""
    parser = PiStreamParser()
    finished = False
    try:
        executor = ex.get_executor(node)
    except ex.ExecutorError as e:
        yield event("error", message=f"Could not reach {node.name}: {e}")
        return
    try:
        with executor:
            provider, model = pi_selected_model(executor, service_id)
            command = pi_command(service_id, session_id, message, provider, model)
            for line in executor.stream(command, stop=stop):
                code = ex.parse_exit_marker(line)
                if code is not None:
                    finished = True
                    yield from parser.exit(code)
                    break
                yield from parser.feed(line)
    except Exception as e:  # noqa: BLE001 - the response has started; report it in the stream
        yield event("error", message=f"Lost the connection to {node.name}: {e}")
    finally:
        if not finished:
            # The browser went away mid-turn: closing the SSH channel doesn't stop `docker exec`.
            try:
                with ex.get_executor(node) as executor:
                    executor.run(pi_abort_command(service_id, session_id), timeout=15)
            except Exception:  # noqa: BLE001 - best effort
                pass
    if finished:
        yield event("done")

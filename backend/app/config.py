import os
from pathlib import Path
from pydantic import BaseModel

BASE_DIR = Path(__file__).resolve().parent.parent


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _env_list(name: str, default: list[str]) -> list[str]:
    raw = os.environ.get(name)
    if not raw:
        return default
    return [item.strip() for item in raw.split(",") if item.strip()]


DATA_DIR = Path(os.environ.get("HOMEORCH_DATA_DIR", BASE_DIR / "data")).expanduser()
DATA_DIR.mkdir(exist_ok=True, parents=True)

DB_PATH = DATA_DIR / "homelab.db"
COMPOSE_OUTPUT_DIR = DATA_DIR / "compose_stacks"
COMPOSE_OUTPUT_DIR.mkdir(exist_ok=True, parents=True)


class Settings(BaseModel):
    app_name: str = "HomeOrch Homelab Manager"
    version: str = "2.0.0"
    data_dir: Path = DATA_DIR
    db_path: Path = DB_PATH
    compose_output_dir: Path = COMPOSE_OUTPUT_DIR
    # Persisted SSH host keys (trust-on-first-use; a changed key is rejected).
    known_hosts_path: Path = DATA_DIR / "known_hosts"
    # Extra origins allowed to call the API from a browser. HomeOrch's own origin and
    # loopback origins (the Vite dev server) are always allowed; "*" allows any site.
    cors_origins: list[str] = [o.rstrip("/") for o in _env_list("HOMEORCH_CORS_ORIGINS", [])]
    # Without an API token, only these hostnames (plus IP addresses, single-label names and
    # .local/.lan/.home/.home.arpa/.internal names) may be used to reach HomeOrch.
    allowed_hosts: list[str] = _env_list("HOMEORCH_ALLOWED_HOSTS", [])

    # When set, every /api request must carry `Authorization: Bearer <token>`.
    api_token: str | None = os.environ.get("HOMEORCH_API_TOKEN") or None

    # Seed the original 4-node example fleet (fake IPs). Off by default.
    seed_demo: bool = _env_bool("HOMEORCH_SEED_DEMO", False)

    # Register the machine running HomeOrch as a "local" node on first start.
    register_local_node: bool = _env_bool("HOMEORCH_REGISTER_LOCAL_NODE", True)
    # Address other nodes / the browser should use to reach the local node.
    local_hostname: str | None = os.environ.get("HOMEORCH_LOCAL_HOSTNAME") or None
    local_deploy_dir: str = os.environ.get("HOMEORCH_LOCAL_DEPLOY_DIR", "/opt/homelab")

    # Host agent (host-agent/agent.py) that lists and manages dev servers running natively on
    # the machine hosting this container. Docker Desktop exposes the host as host.docker.internal.
    host_agent_url: str = os.environ.get("HOMEORCH_HOST_AGENT_URL", "http://host.docker.internal:8765").rstrip("/")
    host_agent_token: str | None = (os.environ.get("HOMEORCH_HOST_AGENT_TOKEN")
                                    or os.environ.get("HOMEORCH_API_TOKEN") or None)

    # Nightly OS update checks and installs in each node's maintenance window.
    update_scheduler: bool = _env_bool("HOMEORCH_UPDATE_SCHEDULER", True)

    # Timeouts (seconds) for remote commands.
    command_timeout: int = int(os.environ.get("HOMEORCH_COMMAND_TIMEOUT", "30"))
    ssh_connect_timeout: int = int(os.environ.get("HOMEORCH_SSH_CONNECT_TIMEOUT", "8"))


settings = Settings()

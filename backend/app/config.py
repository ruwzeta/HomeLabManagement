import os
import secrets
import time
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

API_TOKEN_FILE = DATA_DIR / "api_token"


def _load_api_token() -> tuple[str, bool]:
    """HOMEORCH_API_TOKEN, else the token saved in the data folder, else a new one saved
    there, so the API is never left open. Returns (token, newly generated)."""
    if os.environ.get("HOMEORCH_API_TOKEN"):
        return os.environ["HOMEORCH_API_TOKEN"], False
    try:
        saved = API_TOKEN_FILE.read_text().strip()
        if saved:
            return saved, False
    except OSError:
        pass
    # Exclusive create: if another worker got there first, use its token instead (waiting
    # briefly in case it hasn't finished writing).
    token = secrets.token_hex(32)
    try:
        fd = os.open(API_TOKEN_FILE, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        for _ in range(50):
            saved = API_TOKEN_FILE.read_text().strip()
            if saved:
                return saved, False
            time.sleep(0.1)
        raise RuntimeError(f"{API_TOKEN_FILE} is empty; delete it and restart HomeOrch.")
    with os.fdopen(fd, "w") as f:
        f.write(token + "\n")
    return token, True


_API_TOKEN, API_TOKEN_GENERATED = _load_api_token()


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

    # Every /api request must carry `Authorization: Bearer <token>`. Without HOMEORCH_API_TOKEN
    # a token is generated on first start and kept in <data dir>/api_token.
    api_token: str | None = _API_TOKEN
    api_token_file: Path = API_TOKEN_FILE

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

    # Sample every node's metrics each minute for the Analytics tab and alerts.
    metrics_sampler: bool = _env_bool("HOMEORCH_METRICS_SAMPLER", True)

    # Scheduled backups, and the restic image that runs every backup, restore and check on the nodes.
    backup_scheduler: bool = _env_bool("HOMEORCH_BACKUP_SCHEDULER", True)
    restic_image: str = os.environ.get("HOMEORCH_RESTIC_IMAGE", "restic/restic:0.18.0")

    # Start queued GPU jobs, and pause training when the overnight hours end.
    gpu_queue: bool = _env_bool("HOMEORCH_GPU_QUEUE", True)
    # Service Hub health checks, every minute.
    connector_checks: bool = _env_bool("HOMEORCH_CONNECTOR_CHECKS", True)

    # Timeouts (seconds) for remote commands.
    command_timeout: int = int(os.environ.get("HOMEORCH_COMMAND_TIMEOUT", "30"))
    ssh_connect_timeout: int = int(os.environ.get("HOMEORCH_SSH_CONNECT_TIMEOUT", "8"))


settings = Settings()

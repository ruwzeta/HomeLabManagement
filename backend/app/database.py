import json
import logging
import os
import secrets as pysecrets
import socket
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import AsyncIterator, Dict, Iterable, List, Optional

import aiosqlite

from app.config import settings
from app.models import (
    DeploymentLog, Job, LLMEndpoint, MLDataset, MLPlan, MLRun, Node, NodeUpdateState, ServiceAllocation,
    ServiceTemplate, UpdateRun,
)
from app.services.catalog import BUILTIN_IDS, merge_catalog

logger = logging.getLogger(__name__)

NODE_COLUMNS = {
    "id": "TEXT PRIMARY KEY",
    "name": "TEXT NOT NULL",
    "hostname": "TEXT NOT NULL",
    "os_type": "TEXT NOT NULL",
    "connection_type": "TEXT NOT NULL DEFAULT 'ssh'",
    "cpu_cores": "INTEGER NOT NULL",
    "ram_gb": "REAL NOT NULL",
    "disk_gb": "REAL NOT NULL",
    "has_gpu": "INTEGER NOT NULL",
    "gpu_info": "TEXT NOT NULL",
    "gpu_vendor": "TEXT NOT NULL DEFAULT 'none'",
    "gpu_count": "INTEGER NOT NULL DEFAULT 0",
    "gpu_vram_gb": "REAL NOT NULL DEFAULT 0",
    "ssh_user": "TEXT NOT NULL",
    "ssh_port": "INTEGER NOT NULL",
    "ssh_auth_type": "TEXT NOT NULL",
    "ssh_key_path": "TEXT",
    "ssh_password": "TEXT",
    "deploy_dir": "TEXT NOT NULL",
    "is_portainer_server": "INTEGER NOT NULL",
    "status": "TEXT NOT NULL",
    "docker_version": "TEXT",
    "containers_running": "INTEGER NOT NULL DEFAULT 0",
    "last_checked": "TEXT",
    "notes": "TEXT",
}
NODE_BOOL_FIELDS = {"has_gpu", "is_portainer_server"}


ML_TABLES = {"ml_datasets": MLDataset, "ml_plans": MLPlan, "ml_runs": MLRun}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@asynccontextmanager
async def connect() -> AsyncIterator[aiosqlite.Connection]:
    db = await aiosqlite.connect(settings.db_path)
    db.row_factory = aiosqlite.Row
    try:
        yield db
    finally:
        await db.close()


# ---------------------------------------------------------------------------
# Schema & seeding
# ---------------------------------------------------------------------------

async def _add_missing_columns(db: aiosqlite.Connection, table: str, columns: Dict[str, str]) -> List[str]:
    cursor = await db.execute(f"PRAGMA table_info({table})")
    existing = {row["name"] for row in await cursor.fetchall()}
    added = []
    for name, ddl in columns.items():
        if name not in existing:
            await db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {ddl.replace('PRIMARY KEY', '')}")
            added.append(name)
    return added


def _infer_gpu_vendor(gpu_info: str, has_gpu: bool) -> str:
    info = (gpu_info or "").lower()
    if not has_gpu:
        return "none"
    if "nvidia" in info or "rtx" in info or "gtx" in info or "cuda" in info:
        return "nvidia"
    if "amd" in info or "radeon" in info or "rocm" in info:
        return "amd"
    return "intel"


def detect_local_hostname() -> str:
    if settings.local_hostname:
        return settings.local_hostname
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))  # no packet is sent for UDP connect
            return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"


def _local_os_type() -> str:
    if os.path.exists("/.dockerenv"):
        return "other"
    try:
        with open("/etc/os-release") as f:
            data = dict(line.strip().split("=", 1) for line in f if "=" in line)
        os_id = data.get("ID", "").strip('"')
    except OSError:
        return "other"
    return {"ubuntu": "ubuntu", "pop": "pop_os", "debian": "debian", "fedora": "fedora", "arch": "arch"}.get(os_id, "other")


async def init_db() -> None:
    async with connect() as db:
        cols = ",\n".join(f"{name} {ddl}" for name, ddl in NODE_COLUMNS.items())
        await db.execute(f"CREATE TABLE IF NOT EXISTS nodes ({cols})")
        added = await _add_missing_columns(db, "nodes", NODE_COLUMNS)
        if "gpu_vendor" in added:
            # Upgrade from v1: derive structured GPU info from the free-text field.
            cursor = await db.execute("SELECT id, gpu_info, has_gpu FROM nodes")
            for row in await cursor.fetchall():
                vendor = _infer_gpu_vendor(row["gpu_info"], bool(row["has_gpu"]))
                await db.execute(
                    "UPDATE nodes SET gpu_vendor = ?, gpu_count = ? WHERE id = ?",
                    (vendor, 0 if vendor == "none" else 1, row["id"]),
                )

        await db.execute("""
            CREATE TABLE IF NOT EXISTS allocations (
                service_id TEXT PRIMARY KEY,
                node_id TEXT,
                enabled INTEGER NOT NULL DEFAULT 1,
                port_overrides TEXT DEFAULT '{}',
                env_overrides TEXT DEFAULT '{}',
                volume_overrides TEXT DEFAULT '{}'
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS deployment_logs (
                id TEXT PRIMARY KEY,
                node_id TEXT NOT NULL,
                created_at TEXT NOT NULL,
                status TEXT NOT NULL,
                log_output TEXT NOT NULL
            )
        """)
        await _add_missing_columns(db, "deployment_logs", {"action": "TEXT NOT NULL DEFAULT 'up'"})
        await db.execute("""
            CREATE TABLE IF NOT EXISTS custom_services (
                id TEXT PRIMARY KEY,
                data TEXT NOT NULL
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY,
                node_id TEXT NOT NULL,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL,
                data TEXT NOT NULL
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS llm_endpoints (
                service_id TEXT PRIMARY KEY,
                data TEXT NOT NULL
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS secrets (
                name TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS node_updates (
                node_id TEXT PRIMARY KEY,
                data TEXT NOT NULL
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS update_runs (
                id TEXT PRIMARY KEY,
                node_id TEXT NOT NULL,
                started_at TEXT NOT NULL,
                data TEXT NOT NULL
            )
        """)
        for table in ML_TABLES:
            await db.execute(f"""
                CREATE TABLE IF NOT EXISTS {table} (
                    id TEXT PRIMARY KEY,
                    created_at TEXT NOT NULL,
                    data TEXT NOT NULL
                )
            """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS app_settings (
                key TEXT PRIMARY KEY,
                data TEXT NOT NULL
            )
        """)
        await db.commit()

        cursor = await db.execute("SELECT COUNT(*) AS count FROM nodes")
        row = await cursor.fetchone()
        nodes_empty = bool(row and row["count"] == 0)

    # The database holds SSH passwords, API keys and generated service secrets.
    try:
        os.chmod(settings.db_path, 0o600)
    except OSError:
        pass

    if nodes_empty and settings.seed_demo:
        await _seed_demo()
    elif nodes_empty and settings.register_local_node and os.name != "nt":
        await save_node(Node(
            id="node-local",
            name=f"This host ({socket.gethostname()})",
            hostname=detect_local_hostname(),
            os_type=_local_os_type(),
            connection_type="local",
            ssh_user="local",
            deploy_dir=settings.local_deploy_dir,
            notes="The machine running HomeOrch. Containers are managed through the local Docker socket. "
                  "Use 'Discover hardware' to detect CPU, RAM and GPUs.",
        ))


async def _seed_demo() -> None:
    from app.services.demo_seed import DEMO_NODES, DEMO_PLACEMENTS

    for node in DEMO_NODES:
        await save_node(node.model_copy(deep=True))
    for svc in merge_catalog([]):
        node_id = DEMO_PLACEMENTS.get(svc.id)
        await save_allocation(ServiceAllocation(
            service_id=svc.id,
            node_id=node_id,
            enabled=bool(node_id) and svc.default_enabled,
        ))


# ---------------------------------------------------------------------------
# Nodes
# ---------------------------------------------------------------------------

def _row_to_node(r: aiosqlite.Row) -> Node:
    data = {k: r[k] for k in r.keys()}
    for f in NODE_BOOL_FIELDS:
        data[f] = bool(data[f])
    data["notes"] = data.get("notes") or ""
    return Node(**data)


async def get_all_nodes() -> List[Node]:
    async with connect() as db:
        cursor = await db.execute("SELECT * FROM nodes ORDER BY name ASC")
        return [_row_to_node(r) for r in await cursor.fetchall()]


async def get_node_by_id(node_id: str) -> Optional[Node]:
    async with connect() as db:
        cursor = await db.execute("SELECT * FROM nodes WHERE id = ?", (node_id,))
        r = await cursor.fetchone()
        return _row_to_node(r) if r else None


async def save_node(node: Node) -> Node:
    data = node.model_dump()
    for f in NODE_BOOL_FIELDS:
        data[f] = 1 if data[f] else 0
    columns = list(NODE_COLUMNS.keys())
    placeholders = ", ".join("?" for _ in columns)
    updates = ", ".join(f"{c}=excluded.{c}" for c in columns if c != "id")
    async with connect() as db:
        await db.execute(
            f"INSERT INTO nodes ({', '.join(columns)}) VALUES ({placeholders}) "
            f"ON CONFLICT(id) DO UPDATE SET {updates}",
            [data[c] for c in columns],
        )
        await db.commit()
    return node


async def delete_node(node_id: str) -> bool:
    async with connect() as db:
        cursor = await db.execute("DELETE FROM nodes WHERE id = ?", (node_id,))
        await db.execute("UPDATE allocations SET node_id = NULL WHERE node_id = ?", (node_id,))
        await db.execute("DELETE FROM node_updates WHERE node_id = ?", (node_id,))
        await db.commit()
        return cursor.rowcount > 0


# ---------------------------------------------------------------------------
# Catalog (built-in + custom services)
# ---------------------------------------------------------------------------

async def get_custom_services() -> List[ServiceTemplate]:
    async with connect() as db:
        cursor = await db.execute("SELECT data FROM custom_services ORDER BY id")
        return [ServiceTemplate.model_validate_json(r["data"]) for r in await cursor.fetchall()]


async def load_catalog() -> List[ServiceTemplate]:
    return merge_catalog(await get_custom_services())


async def save_custom_service(template: ServiceTemplate) -> ServiceTemplate:
    if template.id in BUILTIN_IDS:
        raise ValueError(f"'{template.id}' is a built-in service id")
    template.builtin = False
    async with connect() as db:
        await db.execute(
            "INSERT INTO custom_services (id, data) VALUES (?, ?) "
            "ON CONFLICT(id) DO UPDATE SET data=excluded.data",
            (template.id, template.model_dump_json()),
        )
        await db.commit()
    return template


async def delete_custom_service(service_id: str) -> bool:
    async with connect() as db:
        cursor = await db.execute("DELETE FROM custom_services WHERE id = ?", (service_id,))
        await db.execute("DELETE FROM allocations WHERE service_id = ?", (service_id,))
        await db.commit()
        return cursor.rowcount > 0


# ---------------------------------------------------------------------------
# Allocations
# ---------------------------------------------------------------------------

async def get_all_allocations(catalog: Optional[Iterable[ServiceTemplate]] = None) -> List[ServiceAllocation]:
    """Stored allocations. When a catalog is given, services without a stored
    allocation are included as unplaced/disabled so every service has a row."""
    async with connect() as db:
        cursor = await db.execute("SELECT * FROM allocations")
        rows = await cursor.fetchall()

    result: Dict[str, ServiceAllocation] = {}
    for r in rows:
        port_ov = json.loads(r["port_overrides"] or "{}")
        result[r["service_id"]] = ServiceAllocation(
            service_id=r["service_id"],
            node_id=r["node_id"],
            enabled=bool(r["enabled"]),
            port_overrides={int(k): int(v) for k, v in port_ov.items()},
            env_overrides=json.loads(r["env_overrides"] or "{}"),
            volume_overrides=json.loads(r["volume_overrides"] or "{}"),
        )
    if catalog is not None:
        for svc in catalog:
            result.setdefault(svc.id, ServiceAllocation(service_id=svc.id, node_id=None, enabled=False))
    return list(result.values())


async def save_allocation(allocation: ServiceAllocation) -> None:
    async with connect() as db:
        await db.execute("""
            INSERT INTO allocations (service_id, node_id, enabled, port_overrides, env_overrides, volume_overrides)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(service_id) DO UPDATE SET
                node_id=excluded.node_id,
                enabled=excluded.enabled,
                port_overrides=excluded.port_overrides,
                env_overrides=excluded.env_overrides,
                volume_overrides=excluded.volume_overrides
        """, (
            allocation.service_id,
            allocation.node_id,
            1 if allocation.enabled else 0,
            json.dumps(allocation.port_overrides),
            json.dumps(allocation.env_overrides),
            json.dumps(allocation.volume_overrides),
        ))
        await db.commit()


# ---------------------------------------------------------------------------
# External LLM endpoints (servers HomeOrch did not deploy)
# ---------------------------------------------------------------------------

async def list_external_endpoints() -> List[LLMEndpoint]:
    async with connect() as db:
        cursor = await db.execute("SELECT data FROM llm_endpoints ORDER BY service_id")
        return [LLMEndpoint.model_validate_json(r["data"]) for r in await cursor.fetchall()]


async def save_external_endpoint(endpoint: LLMEndpoint) -> LLMEndpoint:
    async with connect() as db:
        await db.execute(
            "INSERT INTO llm_endpoints (service_id, data) VALUES (?, ?)",
            (endpoint.service_id, endpoint.model_dump_json()),
        )
        await db.commit()
    return endpoint


async def delete_external_endpoint(service_id: str) -> bool:
    async with connect() as db:
        cursor = await db.execute("DELETE FROM llm_endpoints WHERE service_id = ?", (service_id,))
        await db.commit()
        return cursor.rowcount > 0


# ---------------------------------------------------------------------------
# Secrets (generated once, referenced from templates as {{secret:name}})
# ---------------------------------------------------------------------------

async def get_or_create_secrets(names: Iterable[str]) -> Dict[str, str]:
    wanted = sorted(set(names))
    if not wanted:
        return {}
    async with connect() as db:
        placeholders = ", ".join("?" for _ in wanted)
        cursor = await db.execute(f"SELECT name, value FROM secrets WHERE name IN ({placeholders})", wanted)
        found = {r["name"]: r["value"] for r in await cursor.fetchall()}
        for name in wanted:
            if name not in found:
                found[name] = pysecrets.token_urlsafe(24)
                await db.execute("INSERT INTO secrets (name, value) VALUES (?, ?)", (name, found[name]))
        await db.commit()
    return found


# ---------------------------------------------------------------------------
# App settings (JSON documents by key, e.g. the Home Assistant connection)
# ---------------------------------------------------------------------------

async def get_setting(key: str) -> Optional[str]:
    async with connect() as db:
        cursor = await db.execute("SELECT data FROM app_settings WHERE key = ?", (key,))
        r = await cursor.fetchone()
        return r["data"] if r else None


async def save_setting(key: str, data: str) -> None:
    async with connect() as db:
        await db.execute(
            "INSERT INTO app_settings (key, data) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET data=excluded.data",
            (key, data),
        )
        await db.commit()


# ---------------------------------------------------------------------------
# Deployment history
# ---------------------------------------------------------------------------

async def save_deployment_log(log: DeploymentLog) -> None:
    async with connect() as db:
        await db.execute(
            "INSERT INTO deployment_logs (id, node_id, created_at, status, action, log_output) VALUES (?, ?, ?, ?, ?, ?)",
            (log.id, log.node_id, log.created_at, log.status, log.action, log.log_output),
        )
        await db.commit()


async def list_deployment_logs(node_id: Optional[str] = None, limit: int = 20) -> List[DeploymentLog]:
    query = "SELECT * FROM deployment_logs"
    params: list = []
    if node_id:
        query += " WHERE node_id = ?"
        params.append(node_id)
    query += " ORDER BY created_at DESC LIMIT ?"
    params.append(limit)
    async with connect() as db:
        cursor = await db.execute(query, params)
        return [
            DeploymentLog(
                id=r["id"], node_id=r["node_id"], created_at=r["created_at"],
                status=r["status"], action=r["action"], log_output=r["log_output"],
            )
            for r in await cursor.fetchall()
        ]


# ---------------------------------------------------------------------------
# Jobs
# ---------------------------------------------------------------------------

async def save_job(job: Job) -> Job:
    async with connect() as db:
        await db.execute(
            "INSERT INTO jobs (id, node_id, status, created_at, data) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET status=excluded.status, data=excluded.data",
            (job.id, job.node_id, job.status, job.created_at, job.model_dump_json()),
        )
        await db.commit()
    return job


async def get_job(job_id: str) -> Optional[Job]:
    async with connect() as db:
        cursor = await db.execute("SELECT data FROM jobs WHERE id = ?", (job_id,))
        r = await cursor.fetchone()
        return Job.model_validate_json(r["data"]) if r else None


async def list_jobs(node_id: Optional[str] = None) -> List[Job]:
    query = "SELECT data FROM jobs"
    params: list = []
    if node_id:
        query += " WHERE node_id = ?"
        params.append(node_id)
    query += " ORDER BY created_at DESC"
    async with connect() as db:
        cursor = await db.execute(query, params)
        return [Job.model_validate_json(r["data"]) for r in await cursor.fetchall()]


async def delete_job(job_id: str) -> bool:
    async with connect() as db:
        cursor = await db.execute("DELETE FROM jobs WHERE id = ?", (job_id,))
        await db.commit()
        return cursor.rowcount > 0


# ---------------------------------------------------------------------------
# OS updates: per-node policy + last check, and run history
# ---------------------------------------------------------------------------

async def get_update_state(node_id: str) -> NodeUpdateState:
    async with connect() as db:
        cursor = await db.execute("SELECT data FROM node_updates WHERE node_id = ?", (node_id,))
        r = await cursor.fetchone()
    return NodeUpdateState.model_validate_json(r["data"]) if r else NodeUpdateState(node_id=node_id)


async def save_update_state(state: NodeUpdateState) -> NodeUpdateState:
    async with connect() as db:
        await db.execute(
            "INSERT INTO node_updates (node_id, data) VALUES (?, ?) "
            "ON CONFLICT(node_id) DO UPDATE SET data=excluded.data",
            (state.node_id, state.model_dump_json()),
        )
        await db.commit()
    return state


async def save_update_run(run: UpdateRun) -> None:
    async with connect() as db:
        await db.execute(
            "INSERT INTO update_runs (id, node_id, started_at, data) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET data=excluded.data",
            (run.id, run.node_id, run.started_at, run.model_dump_json()),
        )
        await db.commit()


async def list_update_runs(node_id: Optional[str] = None, limit: int = 20) -> List[UpdateRun]:
    query = "SELECT data FROM update_runs"
    params: list = []
    if node_id:
        query += " WHERE node_id = ?"
        params.append(node_id)
    query += " ORDER BY started_at DESC LIMIT ?"
    params.append(limit)
    async with connect() as db:
        cursor = await db.execute(query, params)
        return [UpdateRun.model_validate_json(r["data"]) for r in await cursor.fetchall()]


# ---------------------------------------------------------------------------
# ML Studio: datasets, plans and runs (one JSON document per row)
# ---------------------------------------------------------------------------

async def save_ml(table: str, item):
    async with connect() as db:
        await db.execute(
            f"INSERT INTO {table} (id, created_at, data) VALUES (?, ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET data=excluded.data",
            (item.id, item.created_at, item.model_dump_json()),
        )
        await db.commit()
    return item


async def get_ml(table: str, item_id: str):
    async with connect() as db:
        cursor = await db.execute(f"SELECT data FROM {table} WHERE id = ?", (item_id,))
        r = await cursor.fetchone()
    return ML_TABLES[table].model_validate_json(r["data"]) if r else None


async def list_ml(table: str) -> list:
    async with connect() as db:
        cursor = await db.execute(f"SELECT data FROM {table} ORDER BY created_at DESC")
        return [ML_TABLES[table].model_validate_json(r["data"]) for r in await cursor.fetchall()]


async def delete_ml(table: str, item_id: str) -> bool:
    async with connect() as db:
        cursor = await db.execute(f"DELETE FROM {table} WHERE id = ?", (item_id,))
        await db.commit()
        return cursor.rowcount > 0

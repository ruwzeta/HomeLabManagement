import asyncio
import json
import logging
import os
import secrets as pysecrets
import socket
import sqlite3
import string
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import AsyncIterator, Dict, Iterable, List, Optional

import aiosqlite

from app.config import settings
from app.models import (
    AlertEvent, Anomaly, BackupJob, Digest, BackupRun, BackupTarget, DeploymentLog, DocDevice, DocPage, Job, LLMEndpoint, MLDataset, MLPlan, MLRun, Node, NodeDocInfo, NodeUpdateState, ServiceAllocation,
    ServiceTemplate, UpdateRun,
)
from app.services.catalog import BUILTIN_IDS, LATE_BUILTIN_IDS, merge_catalog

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


NODE_METRIC_COLUMNS = [
    "cpu_percent", "load_1", "mem_used_mb", "mem_total_mb", "disk_used_gb", "disk_total_gb",
    "net_rx_bps", "net_tx_bps", "gpu_percent", "gpu_mem_used_mb", "gpu_temp_c", "containers_running",
]
CONTAINER_METRIC_COLUMNS = ["cpu_percent", "mem_mb", "net_rx_bps", "net_tx_bps"]

ML_TABLES = {"ml_datasets": MLDataset, "ml_plans": MLPlan, "ml_runs": MLRun}
DOC_TABLES = {"doc_node_info": NodeDocInfo, "doc_devices": DocDevice, "doc_pages": DocPage}
BACKUP_TABLES = {"backup_targets": BackupTarget, "backup_jobs": BackupJob}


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
        await _add_missing_columns(db, "allocations", {"managed": "INTEGER NOT NULL DEFAULT 1",
                                                       "container_name": "TEXT"})
        await db.execute("""
            CREATE TABLE IF NOT EXISTS service_health (
                service_id TEXT NOT NULL,
                ts INTEGER NOT NULL,
                up INTEGER NOT NULL,
                latency_ms REAL
            )
        """)
        await db.execute("CREATE INDEX IF NOT EXISTS service_health_ts ON service_health (service_id, ts)")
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
        node_metric_cols = ", ".join(f"{c} REAL" for c in NODE_METRIC_COLUMNS)
        for table in ("node_samples", "node_samples_hourly"):
            await db.execute(f"""
                CREATE TABLE IF NOT EXISTS {table} (
                    node_id TEXT NOT NULL,
                    ts INTEGER NOT NULL,
                    reachable REAL NOT NULL,
                    {node_metric_cols},{" cpu_max REAL, samples INTEGER NOT NULL DEFAULT 1," if table.endswith("hourly") else ""}
                    PRIMARY KEY (node_id, ts)
                )
            """)
            await db.execute(f"CREATE INDEX IF NOT EXISTS {table}_ts ON {table} (ts)")
        container_metric_cols = ", ".join(f"{c} REAL" for c in CONTAINER_METRIC_COLUMNS)
        for table in ("container_samples", "container_samples_hourly"):
            await db.execute(f"""
                CREATE TABLE IF NOT EXISTS {table} (
                    node_id TEXT NOT NULL,
                    name TEXT NOT NULL,
                    ts INTEGER NOT NULL,
                    {container_metric_cols},
                    restart_count INTEGER,{" restarts INTEGER NOT NULL DEFAULT 0," if table.endswith("hourly") else ""}
                    PRIMARY KEY (node_id, name, ts)
                )
            """)
            await db.execute(f"CREATE INDEX IF NOT EXISTS {table}_ts ON {table} (ts)")
        for table in ("node_samples_daily",):
            await db.execute(f"""
                CREATE TABLE IF NOT EXISTS {table} (
                    node_id TEXT NOT NULL,
                    ts INTEGER NOT NULL,
                    reachable REAL NOT NULL,
                    {node_metric_cols}, cpu_max REAL, disk_used_max REAL, samples INTEGER NOT NULL DEFAULT 1,
                    PRIMARY KEY (node_id, ts)
                )
            """)
        await db.execute(f"""
            CREATE TABLE IF NOT EXISTS container_samples_daily (
                node_id TEXT NOT NULL,
                name TEXT NOT NULL,
                ts INTEGER NOT NULL,
                {container_metric_cols},
                restarts INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (node_id, name, ts)
            )
        """)
        # Home Assistant sensors: a number in value, or a text state (also "unavailable", "unknown",
        # "missing" when the entity is gone). updated_ts is when HA last heard from the sensor.
        await db.execute("""
            CREATE TABLE IF NOT EXISTS sensor_samples (
                entity_id TEXT NOT NULL,
                ts INTEGER NOT NULL,
                value REAL,
                state TEXT,
                updated_ts INTEGER,
                changed_ts INTEGER,
                PRIMARY KEY (entity_id, ts)
            )
        """)
        await db.execute("CREATE INDEX IF NOT EXISTS sensor_samples_ts ON sensor_samples (ts)")
        for table in ("sensor_samples_hourly", "sensor_samples_daily"):
            await db.execute(f"""
                CREATE TABLE IF NOT EXISTS {table} (
                    entity_id TEXT NOT NULL,
                    ts INTEGER NOT NULL,
                    value REAL,
                    value_min REAL,
                    value_max REAL,
                    samples INTEGER NOT NULL DEFAULT 0,
                    good INTEGER NOT NULL DEFAULT 0,
                    active INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (entity_id, ts)
                )
            """)
        # One row per sampler run: tells "HomeOrch was off" apart from "the source didn't answer".
        await db.execute("""
            CREATE TABLE IF NOT EXISTS collector_runs (
                ts INTEGER PRIMARY KEY,
                nodes INTEGER NOT NULL DEFAULT 0,
                sensors INTEGER NOT NULL DEFAULT 0
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS health_daily (
                day TEXT PRIMARY KEY,
                data TEXT NOT NULL
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS anomaly_events (
                id TEXT PRIMARY KEY,
                key TEXT NOT NULL,
                started INTEGER NOT NULL,
                ended INTEGER,
                data TEXT NOT NULL
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS digests (
                id TEXT PRIMARY KEY,
                created_at TEXT NOT NULL,
                data TEXT NOT NULL
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS alert_events (
                id TEXT PRIMARY KEY,
                key TEXT NOT NULL,
                started_at TEXT NOT NULL,
                resolved_at TEXT,
                data TEXT NOT NULL
            )
        """)
        for table in DOC_TABLES:
            await db.execute(f"""
                CREATE TABLE IF NOT EXISTS {table} (
                    id TEXT PRIMARY KEY,
                    data TEXT NOT NULL
                )
            """)
        for table in BACKUP_TABLES:
            await db.execute(f"""
                CREATE TABLE IF NOT EXISTS {table} (
                    id TEXT PRIMARY KEY,
                    created_at TEXT NOT NULL,
                    data TEXT NOT NULL
                )
            """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS backup_runs (
                id TEXT PRIMARY KEY,
                job_id TEXT,
                target_id TEXT NOT NULL,
                started_at TEXT NOT NULL,
                data TEXT NOT NULL
            )
        """)
        await db.execute("CREATE INDEX IF NOT EXISTS backup_runs_started ON backup_runs (started_at)")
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
    from app.services import datahealth_demo
    try:
        await datahealth_demo.seed()
    except Exception:  # noqa: BLE001 - the demo still works without the synthetic history
        logger.exception("Seeding demo Data Health history failed")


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
        await db.execute("DELETE FROM doc_node_info WHERE id = ?", (node_id,))
        await db.commit()
        deleted = cursor.rowcount > 0
    await unlink_doc_entry(node_id)
    return deleted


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
    if template.id in BUILTIN_IDS and not (template.id in LATE_BUILTIN_IDS
                                           and any(c.id == template.id for c in await get_custom_services())):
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
            managed=bool(r["managed"]),
            container_name=r["container_name"],
        )
    if catalog is not None:
        for svc in catalog:
            result.setdefault(svc.id, ServiceAllocation(service_id=svc.id, node_id=None, enabled=False))
    return list(result.values())


async def save_allocation(allocation: ServiceAllocation) -> None:
    async with connect() as db:
        await db.execute("""
            INSERT INTO allocations (service_id, node_id, enabled, port_overrides, env_overrides, volume_overrides,
                                     managed, container_name)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(service_id) DO UPDATE SET
                node_id=excluded.node_id,
                enabled=excluded.enabled,
                port_overrides=excluded.port_overrides,
                env_overrides=excluded.env_overrides,
                volume_overrides=excluded.volume_overrides,
                managed=excluded.managed,
                container_name=excluded.container_name
        """, (
            allocation.service_id,
            allocation.node_id,
            1 if allocation.enabled else 0,
            json.dumps(allocation.port_overrides),
            json.dumps(allocation.env_overrides),
            json.dumps(allocation.volume_overrides),
            1 if allocation.managed else 0,
            allocation.container_name if not allocation.managed else None,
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

_SECRET_ALPHABET = string.ascii_letters + string.digits


def _new_secret() -> str:
    # Letters and digits only: some apps (Immich, for one) break on symbols in a database password.
    return "".join(pysecrets.choice(_SECRET_ALPHABET) for _ in range(32))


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
                found[name] = _new_secret()
                await db.execute("INSERT INTO secrets (name, value) VALUES (?, ?)", (name, found[name]))
        await db.commit()
    return found


async def set_secret(name: str, value: str) -> None:
    """Stores a value the user supplied (e.g. a cloud API key) under a {{secret:name}}."""
    async with connect() as db:
        await db.execute(
            "INSERT INTO secrets (name, value) VALUES (?, ?) ON CONFLICT(name) DO UPDATE SET value = excluded.value",
            (name, value),
        )
        await db.commit()


async def get_secret(name: str) -> Optional[str]:
    async with connect() as db:
        cursor = await db.execute("SELECT value FROM secrets WHERE name = ?", (name,))
        r = await cursor.fetchone()
        return r["value"] if r else None


async def delete_secret(name: str) -> None:
    async with connect() as db:
        await db.execute("DELETE FROM secrets WHERE name = ?", (name,))
        await db.commit()


async def secret_exists(name: str) -> bool:
    async with connect() as db:
        cursor = await db.execute("SELECT 1 FROM secrets WHERE name = ?", (name,))
        return await cursor.fetchone() is not None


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


# ---------------------------------------------------------------------------
# Docs: per-node details, extra devices and notes pages (one JSON document per row)
# ---------------------------------------------------------------------------

def _doc_key(item) -> str:
    return item.node_id if isinstance(item, NodeDocInfo) else item.id


async def save_doc(table: str, item):
    async with connect() as db:
        await db.execute(
            f"INSERT INTO {table} (id, data) VALUES (?, ?) ON CONFLICT(id) DO UPDATE SET data=excluded.data",
            (_doc_key(item), item.model_dump_json()),
        )
        await db.commit()
    return item


async def get_doc(table: str, item_id: str):
    async with connect() as db:
        cursor = await db.execute(f"SELECT data FROM {table} WHERE id = ?", (item_id,))
        r = await cursor.fetchone()
    return DOC_TABLES[table].model_validate_json(r["data"]) if r else None


async def list_docs(table: str) -> list:
    async with connect() as db:
        cursor = await db.execute(f"SELECT data FROM {table}")
        return [DOC_TABLES[table].model_validate_json(r["data"]) for r in await cursor.fetchall()]


async def delete_doc(table: str, item_id: str) -> bool:
    async with connect() as db:
        cursor = await db.execute(f"DELETE FROM {table} WHERE id = ?", (item_id,))
        await db.commit()
        return cursor.rowcount > 0


async def unlink_doc_entry(entry_id: str) -> None:
    """Drops references to a removed node or device: uplinks pointing at it and page links."""
    for table in ("doc_node_info", "doc_devices"):
        for item in await list_docs(table):
            if item.connected_to == entry_id:
                item.connected_to = None
                await save_doc(table, item)
    for page in await list_docs("doc_pages"):
        if entry_id in page.entry_ids:
            page.entry_ids = [e for e in page.entry_ids if e != entry_id]
            await save_doc("doc_pages", page)


# ---------------------------------------------------------------------------
# Backups: targets and jobs (one JSON document per row), runs
# ---------------------------------------------------------------------------

async def save_backup(table: str, item):
    async with connect() as db:
        await db.execute(
            f"INSERT INTO {table} (id, created_at, data) VALUES (?, ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET data=excluded.data",
            (item.id, item.created_at, item.model_dump_json()),
        )
        await db.commit()
    return item


async def get_backup(table: str, item_id: str):
    async with connect() as db:
        cursor = await db.execute(f"SELECT data FROM {table} WHERE id = ?", (item_id,))
        r = await cursor.fetchone()
    return BACKUP_TABLES[table].model_validate_json(r["data"]) if r else None


async def list_backups(table: str) -> list:
    async with connect() as db:
        cursor = await db.execute(f"SELECT data FROM {table} ORDER BY created_at")
        return [BACKUP_TABLES[table].model_validate_json(r["data"]) for r in await cursor.fetchall()]


async def delete_backup(table: str, item_id: str) -> bool:
    async with connect() as db:
        cursor = await db.execute(f"DELETE FROM {table} WHERE id = ?", (item_id,))
        await db.commit()
        return cursor.rowcount > 0


async def save_backup_run(run: BackupRun) -> None:
    async with connect() as db:
        await db.execute(
            "INSERT INTO backup_runs (id, job_id, target_id, started_at, data) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET data=excluded.data",
            (run.id, run.job_id, run.target_id, run.started_at, run.model_dump_json()),
        )
        await db.commit()


async def get_backup_run(run_id: str) -> Optional[BackupRun]:
    async with connect() as db:
        cursor = await db.execute("SELECT data FROM backup_runs WHERE id = ?", (run_id,))
        r = await cursor.fetchone()
    return BackupRun.model_validate_json(r["data"]) if r else None


async def list_backup_runs(job_id: Optional[str] = None, target_id: Optional[str] = None,
                           limit: int = 50, status: Optional[str] = None) -> List[BackupRun]:
    query = "SELECT data FROM backup_runs"
    where, params = [], []
    if job_id:
        where.append("job_id = ?")
        params.append(job_id)
    if target_id:
        where.append("target_id = ?")
        params.append(target_id)
    if status:
        where.append("json_extract(data, '$.status') = ?")
        params.append(status)
    if where:
        query += " WHERE " + " AND ".join(where)
    query += " ORDER BY started_at DESC LIMIT ?"
    params.append(limit)
    async with connect() as db:
        cursor = await db.execute(query, params)
        return [BackupRun.model_validate_json(r["data"]) for r in await cursor.fetchall()]


async def snapshot_database(dest: str) -> None:
    """A consistent copy of HomeOrch's database (SQLite online backup), even while it is in use."""
    def copy() -> None:
        src = sqlite3.connect(settings.db_path)
        out = sqlite3.connect(dest)
        try:
            src.backup(out)
        finally:
            out.close()
            src.close()
        os.chmod(dest, 0o600)

    await asyncio.to_thread(copy)


# ---------------------------------------------------------------------------
# Insights: metric samples (per minute), hourly averages, alert events
# ---------------------------------------------------------------------------

# Raw container samples with the restarts since the previous known restart count of the same
# container (rises only: a drop means the container was recreated; samples without a count are
# skipped). Parameters: from ts, until ts, twice.
_RAW_WITH_RESTARTS = f"""
    SELECT s.node_id AS node_id, s.name AS name, s.ts AS ts,
           {', '.join(f's.{c} AS {c}' for c in CONTAINER_METRIC_COLUMNS)},
           s.restart_count AS restart_count, COALESCE(d.restarts, 0) AS restarts
    FROM container_samples s
    LEFT JOIN (
        SELECT node_id, name, ts,
               MAX(0, COALESCE(restart_count - LAG(restart_count) OVER w, 0)) AS restarts
        FROM container_samples WHERE ts >= ? AND ts < ? AND restart_count IS NOT NULL
        WINDOW w AS (PARTITION BY node_id, name ORDER BY ts)
    ) d ON d.node_id = s.node_id AND d.name = s.name AND d.ts = s.ts
    WHERE s.ts >= ? AND s.ts < ?
"""
# How far before a window to read, so its first sample has a previous one to compare with.
RESTART_LOOKBACK = 3600


async def save_samples(node_rows: List[Dict], container_rows: List[Dict]) -> None:
    node_cols = ["node_id", "ts", "reachable", *NODE_METRIC_COLUMNS]
    ctr_cols = ["node_id", "name", "ts", *CONTAINER_METRIC_COLUMNS, "restart_count"]
    async with connect() as db:
        if node_rows:
            await db.executemany(
                f"INSERT OR REPLACE INTO node_samples ({', '.join(node_cols)}) "
                f"VALUES ({', '.join('?' for _ in node_cols)})",
                [[r.get(c) for c in node_cols] for r in node_rows],
            )
        if container_rows:
            await db.executemany(
                f"INSERT OR REPLACE INTO container_samples ({', '.join(ctr_cols)}) "
                f"VALUES ({', '.join('?' for _ in ctr_cols)})",
                [[r.get(c) for c in ctr_cols] for r in container_rows],
            )
        await db.commit()


async def roll_up_hours(since_ts: int, until_ts: int) -> None:
    """Averages complete hours in [since_ts, until_ts) into the hourly tables (idempotent)."""
    node_avgs = ", ".join(f"AVG({c})" for c in NODE_METRIC_COLUMNS)
    ctr_avgs = ", ".join(f"AVG({c})" for c in CONTAINER_METRIC_COLUMNS)
    async with connect() as db:
        await db.execute(
            f"INSERT OR REPLACE INTO node_samples_hourly "
            f"(node_id, ts, reachable, {', '.join(NODE_METRIC_COLUMNS)}, cpu_max, samples) "
            f"SELECT node_id, (ts / 3600) * 3600, AVG(reachable), {node_avgs}, MAX(cpu_percent), COUNT(*) "
            "FROM node_samples "
            "WHERE ts >= ? AND ts < ? GROUP BY node_id, ts / 3600",
            (since_ts, until_ts),
        )
        await db.execute(
            f"INSERT OR REPLACE INTO container_samples_hourly "
            f"(node_id, name, ts, {', '.join(CONTAINER_METRIC_COLUMNS)}, restart_count, restarts) "
            f"SELECT node_id, name, (ts / 3600) * 3600, {ctr_avgs}, MAX(restart_count), SUM(restarts) "
            f"FROM ({_RAW_WITH_RESTARTS}) WHERE ts >= ? AND ts < ? GROUP BY node_id, name, ts / 3600",
            (since_ts - RESTART_LOOKBACK, until_ts, since_ts - RESTART_LOOKBACK, until_ts, since_ts, until_ts),
        )
        await db.commit()


async def last_rolled_hour() -> Optional[int]:
    async with connect() as db:
        cursor = await db.execute("SELECT MAX(ts) AS ts FROM node_samples_hourly")
        r = await cursor.fetchone()
    return r["ts"] if r else None


async def prune_samples(raw_before: int, hourly_before: int) -> None:
    async with connect() as db:
        for table in ("node_samples", "container_samples"):
            await db.execute(f"DELETE FROM {table} WHERE ts < ?", (raw_before,))
        for table in ("node_samples_hourly", "container_samples_hourly"):
            await db.execute(f"DELETE FROM {table} WHERE ts < ?", (hourly_before,))
        await db.commit()


def _weighted_avg(expr: str, weight: str) -> str:
    return f"SUM(({expr}) * {weight}) / SUM(CASE WHEN ({expr}) IS NOT NULL THEN {weight} END)"


async def node_series(node_id: str, since_ts: int, bucket: int, hourly: bool) -> List[Dict]:
    # Hourly rows are weighted by how many samples they hold, so a partly sampled hour counts less.
    table, w = ("node_samples_hourly", "samples") if hourly else ("node_samples", "1")
    avgs = ", ".join(_weighted_avg(c, w) + f" AS {c}" for c in NODE_METRIC_COLUMNS)
    async with connect() as db:
        cursor = await db.execute(
            f"SELECT (ts / ?) * ? AS ts, {_weighted_avg('reachable', w)} AS reachable, {avgs} FROM {table} "
            "WHERE node_id = ? AND ts >= ? GROUP BY ts / ? ORDER BY ts",
            (bucket, bucket, node_id, since_ts, bucket),
        )
        return [dict(r) for r in await cursor.fetchall()]


async def container_series(node_id: str, since_ts: int, bucket: int, hourly: bool) -> List[Dict]:
    """Per container and bucket: averages and the restarts in that bucket (``restarts``)."""
    avgs = ", ".join(f"AVG({c}) AS {c}" for c in CONTAINER_METRIC_COLUMNS)
    if hourly:
        source, params = "container_samples_hourly", []
    else:
        source = f"({_RAW_WITH_RESTARTS})"
        params = [since_ts - RESTART_LOOKBACK, 2 ** 62] * 2
    async with connect() as db:
        cursor = await db.execute(
            f"SELECT name, (ts / ?) * ? AS ts, {avgs}, SUM(restarts) AS restarts FROM {source} "
            "WHERE node_id = ? AND ts >= ? GROUP BY name, ts / ? ORDER BY name, ts",
            (bucket, bucket, *params, node_id, since_ts, bucket),
        )
        return [dict(r) for r in await cursor.fetchall()]


async def node_overview(since_ts: int) -> Dict[str, Dict]:
    """Per node: uptime, average and peak CPU, average memory share since ``since_ts``.
    Hourly averages cover older data, raw samples the hours not yet rolled up; each hourly
    row weighs as many samples as it averaged."""
    async with connect() as db:
        cursor = await db.execute("SELECT COALESCE(MAX(ts), 0) + 3600 AS t FROM node_samples_hourly")
        rolled_until = max((await cursor.fetchone())["t"], since_ts)
        cursor = await db.execute(
            """
            SELECT node_id, {uptime} AS uptime, {cpu} AS avg_cpu, MAX(cpu_peak) AS peak_cpu, {mem} AS avg_mem
            FROM (
                SELECT node_id, reachable, cpu_percent, COALESCE(cpu_max, cpu_percent) AS cpu_peak,
                       mem_used_mb, mem_total_mb, samples AS w
                FROM node_samples_hourly WHERE ts >= ?
                UNION ALL
                SELECT node_id, reachable, cpu_percent, cpu_percent, mem_used_mb, mem_total_mb, 1 AS w
                FROM node_samples WHERE ts >= ?
            ) GROUP BY node_id
            """.format(
                uptime=_weighted_avg("reachable", "w"),
                cpu=_weighted_avg("cpu_percent", "w"),
                mem=_weighted_avg("100.0 * mem_used_mb / NULLIF(mem_total_mb, 0)", "w"),
            ),
            (since_ts, rolled_until),
        )
        stats = {r["node_id"]: dict(r) for r in await cursor.fetchall()}
        cursor = await db.execute(
            """
            SELECT s.node_id, s.ts, s.reachable, s.disk_used_gb, s.disk_total_gb FROM node_samples s
            JOIN (SELECT node_id, MAX(ts) AS ts FROM node_samples GROUP BY node_id) last
              ON last.node_id = s.node_id AND last.ts = s.ts
            """
        )
        for r in await cursor.fetchall():
            stats.setdefault(r["node_id"], {"node_id": r["node_id"]}).update(
                last_ts=r["ts"], last_reachable=r["reachable"],
                disk_used_gb=r["disk_used_gb"], disk_total_gb=r["disk_total_gb"],
            )
    return stats


async def placement_node_stats(since_ts: int) -> Dict[str, Dict]:
    """Per node over raw samples since ``since_ts``: share of samples reachable, average and peak
    CPU %, average and peak memory, and the latest sample's memory, disk and reachability."""
    async with connect() as db:
        cursor = await db.execute(
            """
            SELECT node_id, COUNT(*) AS samples, AVG(reachable) AS uptime,
                   AVG(cpu_percent) AS cpu_avg, MAX(cpu_percent) AS cpu_peak,
                   AVG(mem_used_mb) AS mem_avg, MAX(mem_used_mb) AS mem_peak, MAX(mem_total_mb) AS mem_total
            FROM node_samples WHERE ts >= ? GROUP BY node_id
            """,
            (since_ts,),
        )
        stats = {r["node_id"]: dict(r) for r in await cursor.fetchall()}
        cursor = await db.execute(
            """
            SELECT s.node_id, s.ts, s.reachable, s.mem_used_mb, s.mem_total_mb, s.disk_used_gb, s.disk_total_gb
            FROM node_samples s
            JOIN (SELECT node_id, MAX(ts) AS ts FROM node_samples WHERE ts >= ? GROUP BY node_id) last
              ON last.node_id = s.node_id AND last.ts = s.ts
            """,
            (since_ts,),
        )
        for r in await cursor.fetchall():
            stats.setdefault(r["node_id"], {"node_id": r["node_id"]}).update(
                last_ts=r["ts"], last_reachable=r["reachable"], last_mem_used=r["mem_used_mb"],
                last_mem_total=r["mem_total_mb"], disk_used_gb=r["disk_used_gb"], disk_total_gb=r["disk_total_gb"],
            )
    return stats


async def placement_container_stats(since_ts: int) -> List[Dict]:
    """Per (node, container) over raw samples since ``since_ts``: average and peak memory and CPU,
    and when it was last seen."""
    async with connect() as db:
        cursor = await db.execute(
            """
            SELECT node_id, name, AVG(mem_mb) AS mem_avg, MAX(mem_mb) AS mem_peak,
                   AVG(cpu_percent) AS cpu_avg, MAX(cpu_percent) AS cpu_peak, MAX(ts) AS last_ts
            FROM container_samples WHERE ts >= ? GROUP BY node_id, name
            """,
            (since_ts,),
        )
        return [dict(r) for r in await cursor.fetchall()]


def count_restarts(counts: Iterable[Optional[float]]) -> int:
    """Restarts in a chronological series of restart counts. A drop means the container was
    recreated (its count starts again), so only rises are counted."""
    total, prev = 0, None
    for c in counts:
        if c is None:
            continue
        if prev is not None and c > prev:
            total += int(c - prev)
        prev = c
    return total


async def restart_increase(node_id: str, name: str, since_ts: int) -> int:
    async with connect() as db:
        cursor = await db.execute(
            "SELECT restart_count FROM container_samples WHERE node_id = ? AND name = ? AND ts >= ? ORDER BY ts",
            (node_id, name, since_ts),
        )
        return count_restarts(r["restart_count"] for r in await cursor.fetchall())


async def activity_rows(since_iso: str) -> Dict[str, List[Dict]]:
    """Raw rows for the activity summary: deploys, update runs, ML runs and jobs since a time."""
    async with connect() as db:
        cursor = await db.execute(
            "SELECT created_at, status FROM deployment_logs WHERE created_at >= ?", (since_iso,))
        deploys = [dict(r) for r in await cursor.fetchall()]
        cursor = await db.execute("SELECT data FROM update_runs WHERE started_at >= ?", (since_iso,))
        updates = [UpdateRun.model_validate_json(r["data"]) for r in await cursor.fetchall()]
        cursor = await db.execute("SELECT data FROM ml_runs WHERE created_at >= ?", (since_iso,))
        ml_runs = [MLRun.model_validate_json(r["data"]) for r in await cursor.fetchall()]
        cursor = await db.execute("SELECT data FROM jobs WHERE created_at >= ?", (since_iso,))
        jobs = [Job.model_validate_json(r["data"]) for r in await cursor.fetchall()]
    return {"deploys": deploys, "updates": updates, "ml_runs": ml_runs, "jobs": jobs}


async def save_alert(event: AlertEvent) -> None:
    async with connect() as db:
        await db.execute(
            "INSERT INTO alert_events (id, key, started_at, resolved_at, data) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET resolved_at=excluded.resolved_at, data=excluded.data",
            (event.id, event.key, event.started_at, event.resolved_at, event.model_dump_json()),
        )
        await db.commit()


async def open_alerts() -> List[AlertEvent]:
    async with connect() as db:
        cursor = await db.execute(
            "SELECT data FROM alert_events WHERE resolved_at IS NULL ORDER BY started_at DESC")
        return [AlertEvent.model_validate_json(r["data"]) for r in await cursor.fetchall()]


async def list_alerts(limit: int = 50) -> List[AlertEvent]:
    async with connect() as db:
        cursor = await db.execute(
            "SELECT data FROM alert_events ORDER BY resolved_at IS NOT NULL, started_at DESC LIMIT ?", (limit,))
        return [AlertEvent.model_validate_json(r["data"]) for r in await cursor.fetchall()]


async def prune_alerts(before_iso: str) -> None:
    async with connect() as db:
        await db.execute(
            "DELETE FROM alert_events WHERE resolved_at IS NOT NULL AND resolved_at < ?", (before_iso,))
        await db.commit()


# ---------------------------------------------------------------------------
# Data Health: HA sensor samples, sampler heartbeat, daily rollups, anomalies, digests
# ---------------------------------------------------------------------------

# Text states that mean "no usable reading". Anything else counts as a good sample.
BAD_STATES = ("unavailable", "unknown", "missing")
# Text states that mean idle / off, for "active hours" of media players and presence-like sensors.
IDLE_STATES = ("off", "offline", "idle", "standby", "away", "not_home", "paused", "snooze", "none", "")


async def save_sensor_samples(rows: List[Dict]) -> None:
    if not rows:
        return
    cols = ["entity_id", "ts", "value", "state", "updated_ts", "changed_ts"]
    async with connect() as db:
        await db.executemany(
            f"INSERT OR REPLACE INTO sensor_samples ({', '.join(cols)}) VALUES ({', '.join('?' for _ in cols)})",
            [[r.get(c) for c in cols] for r in rows],
        )
        await db.commit()


async def save_heartbeat(ts: int, nodes: int, sensors: int) -> None:
    async with connect() as db:
        await db.execute("INSERT OR REPLACE INTO collector_runs (ts, nodes, sensors) VALUES (?, ?, ?)",
                         (ts, nodes, sensors))
        await db.commit()


def _sensor_rollup_select(source: str, bucket: int, hourly_source: bool) -> str:
    bad = ", ".join(f"'{s}'" for s in BAD_STATES)
    idle = ", ".join(f"'{s}'" for s in IDLE_STATES + BAD_STATES)
    if hourly_source:
        return (
            f"SELECT entity_id, (ts / {bucket}) * {bucket}, "
            "SUM(value * good) / NULLIF(SUM(CASE WHEN value IS NOT NULL THEN good END), 0), "
            "MIN(value_min), MAX(value_max), SUM(samples), SUM(good), SUM(active) "
            f"FROM {source} WHERE ts >= ? AND ts < ? GROUP BY entity_id, ts / {bucket}"
        )
    return (
        f"SELECT entity_id, (ts / {bucket}) * {bucket}, AVG(value), MIN(value), MAX(value), COUNT(*), "
        f"SUM(CASE WHEN value IS NOT NULL OR (state IS NOT NULL AND state NOT IN ({bad})) THEN 1 ELSE 0 END), "
        f"SUM(CASE WHEN value IS NULL AND state IS NOT NULL AND LOWER(state) NOT IN ({idle}) THEN 1 ELSE 0 END) "
        f"FROM {source} WHERE ts >= ? AND ts < ? GROUP BY entity_id, ts / {bucket}"
    )


async def roll_up_sensor_hours(since_ts: int, until_ts: int) -> None:
    async with connect() as db:
        await db.execute(
            "INSERT OR REPLACE INTO sensor_samples_hourly "
            "(entity_id, ts, value, value_min, value_max, samples, good, active) "
            + _sensor_rollup_select("sensor_samples", 3600, False),
            (since_ts, until_ts),
        )
        await db.commit()


async def roll_up_days(since_ts: int, until_ts: int) -> None:
    """Rolls complete UTC days in [since_ts, until_ts) of the hourly tables into the daily ones."""
    w = "samples"
    node_avgs = ", ".join(_weighted_avg(c, w) for c in NODE_METRIC_COLUMNS)
    ctr_avgs = ", ".join(f"AVG({c})" for c in CONTAINER_METRIC_COLUMNS)
    async with connect() as db:
        await db.execute(
            f"INSERT OR REPLACE INTO node_samples_daily "
            f"(node_id, ts, reachable, {', '.join(NODE_METRIC_COLUMNS)}, cpu_max, disk_used_max, samples) "
            f"SELECT node_id, (ts / 86400) * 86400, {_weighted_avg('reachable', w)}, {node_avgs}, "
            "MAX(cpu_max), MAX(disk_used_gb), SUM(samples) FROM node_samples_hourly "
            "WHERE ts >= ? AND ts < ? GROUP BY node_id, ts / 86400",
            (since_ts, until_ts),
        )
        await db.execute(
            f"INSERT OR REPLACE INTO container_samples_daily "
            f"(node_id, name, ts, {', '.join(CONTAINER_METRIC_COLUMNS)}, restarts) "
            f"SELECT node_id, name, (ts / 86400) * 86400, {ctr_avgs}, SUM(restarts) FROM container_samples_hourly "
            "WHERE ts >= ? AND ts < ? GROUP BY node_id, name, ts / 86400",
            (since_ts, until_ts),
        )
        await db.execute(
            "INSERT OR REPLACE INTO sensor_samples_daily "
            "(entity_id, ts, value, value_min, value_max, samples, good, active) "
            + _sensor_rollup_select("sensor_samples_hourly", 86400, True),
            (since_ts, until_ts),
        )
        await db.commit()


async def last_rolled_day() -> Optional[int]:
    async with connect() as db:
        cursor = await db.execute("SELECT MAX(ts) AS ts FROM node_samples_daily")
        r = await cursor.fetchone()
    return r["ts"] if r else None


async def last_rolled_sensor_hour() -> Optional[int]:
    async with connect() as db:
        cursor = await db.execute("SELECT MAX(ts) AS ts FROM sensor_samples_hourly")
        r = await cursor.fetchone()
    return r["ts"] if r else None


async def prune_data_health(raw_before: int, hourly_before: int, daily_before: int, heartbeat_before: int) -> None:
    daily_iso = datetime.fromtimestamp(daily_before, timezone.utc).isoformat(timespec="seconds")
    async with connect() as db:
        await db.execute("DELETE FROM sensor_samples WHERE ts < ?", (raw_before,))
        await db.execute("DELETE FROM sensor_samples_hourly WHERE ts < ?", (hourly_before,))
        for table in ("node_samples_daily", "container_samples_daily", "sensor_samples_daily"):
            await db.execute(f"DELETE FROM {table} WHERE ts < ?", (daily_before,))
        await db.execute("DELETE FROM collector_runs WHERE ts < ?", (heartbeat_before,))
        await db.execute("DELETE FROM anomaly_events WHERE started < ? AND ended IS NOT NULL", (daily_before,))
        await db.execute("DELETE FROM digests WHERE created_at < ?", (daily_iso,))
        await db.execute("DELETE FROM health_daily WHERE day < ?", (daily_iso[:10],))
        await db.commit()


async def heartbeat_times(since_ts: int) -> List[int]:
    async with connect() as db:
        cursor = await db.execute("SELECT ts FROM collector_runs WHERE ts >= ? ORDER BY ts", (since_ts,))
        return [r["ts"] for r in await cursor.fetchall()]


async def heartbeat_count(since_ts: int, until_ts: int = 2 ** 62) -> Dict[str, Optional[int]]:
    async with connect() as db:
        cursor = await db.execute(
            "SELECT COUNT(*) AS n, MIN(ts) AS first FROM collector_runs WHERE ts >= ? AND ts < ?", (since_ts, until_ts))
        r = await cursor.fetchone()
        cursor = await db.execute("SELECT MIN(ts) AS first FROM collector_runs")
        first_ever = (await cursor.fetchone())["first"]
    return {"count": r["n"], "first": r["first"], "first_ever": first_ever}


async def node_raw_rows(since_ts: int) -> List[Dict]:
    async with connect() as db:
        cursor = await db.execute(
            "SELECT node_id, ts, reachable, cpu_percent, mem_used_mb, mem_total_mb, disk_used_gb, disk_total_gb, "
            "gpu_temp_c FROM node_samples WHERE ts >= ? ORDER BY node_id, ts", (since_ts,))
        return [dict(r) for r in await cursor.fetchall()]


async def sensor_raw_rows(since_ts: int, entity_ids: Optional[List[str]] = None) -> List[Dict]:
    query = "SELECT entity_id, ts, value, state, updated_ts, changed_ts FROM sensor_samples WHERE ts >= ?"
    params: list = [since_ts]
    if entity_ids is not None:
        if not entity_ids:
            return []
        query += f" AND entity_id IN ({', '.join('?' for _ in entity_ids)})"
        params.extend(entity_ids)
    async with connect() as db:
        cursor = await db.execute(query + " ORDER BY entity_id, ts", params)
        return [dict(r) for r in await cursor.fetchall()]


async def container_latest(since_ts: int) -> List[Dict]:
    """Per container seen since a time: last sample time, values and sample count."""
    async with connect() as db:
        cursor = await db.execute(
            "SELECT s.node_id, s.name, s.ts AS last_ts, s.cpu_percent, s.mem_mb, agg.n FROM container_samples s "
            "JOIN (SELECT node_id, name, MAX(ts) AS ts, COUNT(*) AS n FROM container_samples WHERE ts >= ? "
            "      GROUP BY node_id, name) agg ON agg.node_id = s.node_id AND agg.name = s.name AND agg.ts = s.ts",
            (since_ts,))
        return [dict(r) for r in await cursor.fetchall()]


async def coverage_counts(since_ts: int) -> Dict[str, Dict[str, float]]:
    """Good samples and the first sample time per source since a time, from the hourly tables plus
    the raw samples of hours not rolled up yet. Keys: node:<id>, sensor:<entity id>."""
    out: Dict[str, Dict[str, float]] = {}
    async with connect() as db:
        cursor = await db.execute("SELECT COALESCE(MAX(ts), 0) + 3600 AS t FROM node_samples_hourly")
        node_until = max((await cursor.fetchone())["t"], since_ts)
        cursor = await db.execute(
            "SELECT node_id, SUM(good) AS good, MIN(ts) AS first FROM ("
            " SELECT node_id, reachable * samples AS good, ts FROM node_samples_hourly WHERE ts >= ?"
            " UNION ALL SELECT node_id, reachable AS good, ts FROM node_samples WHERE ts >= ?"
            ") GROUP BY node_id", (since_ts, node_until))
        for r in await cursor.fetchall():
            out[f"node:{r['node_id']}"] = {"good": r["good"] or 0, "first": r["first"]}
        cursor = await db.execute("SELECT COALESCE(MAX(ts), 0) + 3600 AS t FROM sensor_samples_hourly")
        sensor_until = max((await cursor.fetchone())["t"], since_ts)
        bad = ", ".join(f"'{s}'" for s in BAD_STATES)
        cursor = await db.execute(
            "SELECT entity_id, SUM(good) AS good, MIN(ts) AS first FROM ("
            " SELECT entity_id, good, ts FROM sensor_samples_hourly WHERE ts >= ?"
            " UNION ALL SELECT entity_id, CASE WHEN value IS NOT NULL OR (state IS NOT NULL AND state NOT IN"
            f" ({bad})) THEN 1 ELSE 0 END AS good, ts FROM sensor_samples WHERE ts >= ?"
            ") GROUP BY entity_id", (since_ts, sensor_until))
        for r in await cursor.fetchall():
            out[f"sensor:{r['entity_id']}"] = {"good": r["good"] or 0, "first": r["first"]}
    return out


async def hourly_metric_rows(since_ts: int) -> Dict[str, List[Dict]]:
    """Hourly rows of every source since a time, for baselines and week comparisons."""
    async with connect() as db:
        cursor = await db.execute(
            "SELECT node_id, ts, reachable, samples, cpu_percent, mem_used_mb, mem_total_mb, gpu_temp_c, "
            "disk_used_gb, disk_total_gb FROM node_samples_hourly WHERE ts >= ? ORDER BY ts", (since_ts,))
        nodes = [dict(r) for r in await cursor.fetchall()]
        cursor = await db.execute(
            "SELECT node_id, name, ts, cpu_percent, mem_mb, restarts FROM container_samples_hourly "
            "WHERE ts >= ? ORDER BY ts", (since_ts,))
        containers = [dict(r) for r in await cursor.fetchall()]
        cursor = await db.execute(
            "SELECT entity_id, ts, value, samples, good, active FROM sensor_samples_hourly WHERE ts >= ? ORDER BY ts",
            (since_ts,))
        sensors = [dict(r) for r in await cursor.fetchall()]
    return {"nodes": nodes, "containers": containers, "sensors": sensors}


async def recent_metric_rows(since_ts: int) -> Dict[str, List[Dict]]:
    """Raw rows since a time (minutes), for the "now" side of anomaly checks."""
    async with connect() as db:
        cursor = await db.execute(
            "SELECT node_id, ts, cpu_percent, mem_used_mb, mem_total_mb, gpu_temp_c FROM node_samples "
            "WHERE ts >= ? AND reachable > 0 ORDER BY ts", (since_ts,))
        nodes = [dict(r) for r in await cursor.fetchall()]
        cursor = await db.execute(
            "SELECT node_id, name, ts, cpu_percent, mem_mb FROM container_samples WHERE ts >= ? ORDER BY ts",
            (since_ts,))
        containers = [dict(r) for r in await cursor.fetchall()]
        cursor = await db.execute(
            "SELECT entity_id, ts, value FROM sensor_samples WHERE ts >= ? AND value IS NOT NULL ORDER BY ts",
            (since_ts,))
        sensors = [dict(r) for r in await cursor.fetchall()]
    return {"nodes": nodes, "containers": containers, "sensors": sensors}


async def daily_metric_rows(since_ts: int) -> Dict[str, List[Dict]]:
    async with connect() as db:
        cursor = await db.execute(
            "SELECT node_id, ts, disk_used_gb, disk_total_gb, mem_used_mb, mem_total_mb, cpu_percent "
            "FROM node_samples_daily WHERE ts >= ? ORDER BY ts", (since_ts,))
        nodes = [dict(r) for r in await cursor.fetchall()]
        cursor = await db.execute(
            "SELECT entity_id, ts, value FROM sensor_samples_daily WHERE ts >= ? AND value IS NOT NULL ORDER BY ts",
            (since_ts,))
        sensors = [dict(r) for r in await cursor.fetchall()]
    return {"nodes": nodes, "sensors": sensors}


async def sensor_series(entity_id: str, since_ts: int, bucket: int, table: str) -> List[Dict]:
    source = {"raw": "sensor_samples", "hourly": "sensor_samples_hourly", "daily": "sensor_samples_daily"}[table]
    weight = "1" if table == "raw" else "good"
    async with connect() as db:
        cursor = await db.execute(
            f"SELECT (ts / ?) * ? AS ts, {_weighted_avg('value', weight)} AS value FROM {source} "
            "WHERE entity_id = ? AND ts >= ? GROUP BY ts / ? ORDER BY ts",
            (bucket, bucket, entity_id, since_ts, bucket))
        return [dict(r) for r in await cursor.fetchall()]


async def save_health_day(day: str, data: str) -> None:
    async with connect() as db:
        await db.execute("INSERT OR REPLACE INTO health_daily (day, data) VALUES (?, ?)", (day, data))
        await db.commit()


async def health_days(since_day: str) -> List[Dict]:
    async with connect() as db:
        cursor = await db.execute("SELECT day, data FROM health_daily WHERE day >= ? ORDER BY day", (since_day,))
        return [{"day": r["day"], "data": json.loads(r["data"])} for r in await cursor.fetchall()]


async def save_anomaly_event(event_id: str, key: str, anomaly: Anomaly, ended: Optional[int]) -> None:
    async with connect() as db:
        await db.execute(
            "INSERT INTO anomaly_events (id, key, started, ended, data) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET ended=excluded.ended, data=excluded.data",
            (event_id, key, anomaly.started, ended, anomaly.model_dump_json()),
        )
        await db.commit()


async def open_anomaly_events() -> Dict[str, Dict]:
    async with connect() as db:
        cursor = await db.execute("SELECT id, key, data FROM anomaly_events WHERE ended IS NULL")
        return {r["key"]: {"id": r["id"], "anomaly": Anomaly.model_validate_json(r["data"])}
                for r in await cursor.fetchall()}


async def anomaly_events_since(since_ts: int, source_id: Optional[str] = None) -> List[Anomaly]:
    query = "SELECT data, ended FROM anomaly_events WHERE (ended IS NULL OR ended >= ?)"
    params: list = [since_ts]
    if source_id:
        query += " AND key LIKE ?"
        params.append(f"{source_id}|%")
    async with connect() as db:
        cursor = await db.execute(query + " ORDER BY started DESC", params)
        out = []
        for r in await cursor.fetchall():
            a = Anomaly.model_validate_json(r["data"])
            a.ongoing = r["ended"] is None
            out.append(a)
        return out


async def save_digest(digest: Digest) -> None:
    async with connect() as db:
        await db.execute(
            "INSERT INTO digests (id, created_at, data) VALUES (?, ?, ?) ON CONFLICT(id) DO UPDATE SET data=excluded.data",
            (digest.id, digest.created_at, digest.model_dump_json()),
        )
        await db.commit()


async def list_digests(limit: int = 20) -> List[Digest]:
    async with connect() as db:
        cursor = await db.execute("SELECT data FROM digests ORDER BY created_at DESC, rowid DESC LIMIT ?", (limit,))
        return [Digest.model_validate_json(r["data"]) for r in await cursor.fetchall()]


# ---------------------------------------------------------------------------
# Service Hub health history
# ---------------------------------------------------------------------------

async def save_health_samples(ts: int, rows: List[tuple]) -> None:
    """rows: (service_id, up, latency_ms). Keeps 7 days."""
    async with connect() as db:
        await db.executemany("INSERT INTO service_health (service_id, ts, up, latency_ms) VALUES (?, ?, ?, ?)",
                             [(sid, ts, 1 if up else 0, latency) for sid, up, latency in rows])
        await db.execute("DELETE FROM service_health WHERE ts < ?", (ts - 7 * 86400,))
        await db.commit()


async def health_uptime(since: int) -> Dict[str, float]:
    """service id -> % of checks since `since` that passed."""
    async with connect() as db:
        cursor = await db.execute(
            "SELECT service_id, AVG(up) * 100 AS pct FROM service_health WHERE ts >= ? GROUP BY service_id", (since,))
        return {r["service_id"]: float(r["pct"]) for r in await cursor.fetchall()}

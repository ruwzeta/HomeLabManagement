import json
import aiosqlite
from typing import List, Optional, Dict, Any
from app.config import settings
from app.models import Node, ServiceAllocation, PortMapping, VolumeMapping
from app.services.catalog import DEFAULT_CATALOG

async def get_db():
    db = await aiosqlite.connect(settings.db_path)
    db.row_factory = aiosqlite.Row
    return db

async def init_db():
    db = await get_db()
    try:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS nodes (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                hostname TEXT NOT NULL,
                os_type TEXT NOT NULL,
                cpu_cores INTEGER NOT NULL,
                ram_gb REAL NOT NULL,
                disk_gb REAL NOT NULL,
                has_gpu INTEGER NOT NULL,
                gpu_info TEXT NOT NULL,
                ssh_user TEXT NOT NULL,
                ssh_port INTEGER NOT NULL,
                ssh_auth_type TEXT NOT NULL,
                ssh_key_path TEXT,
                ssh_password TEXT,
                deploy_dir TEXT NOT NULL,
                is_portainer_server INTEGER NOT NULL,
                status TEXT NOT NULL,
                docker_version TEXT,
                containers_running INTEGER NOT NULL DEFAULT 0,
                last_checked TEXT,
                notes TEXT
            )
        """)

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

        await db.commit()

        # Seed initial 4 nodes if empty
        cursor = await db.execute("SELECT COUNT(*) as count FROM nodes")
        row = await cursor.fetchone()
        if row and row["count"] == 0:
            initial_nodes = [
                Node(
                    id="node-ubuntu-1",
                    name="Ubuntu Server 01 (Media & Portainer CE)",
                    hostname="192.168.1.101",
                    os_type="ubuntu",
                    cpu_cores=8,
                    ram_gb=32.0,
                    disk_gb=4000.0,
                    has_gpu=True,
                    gpu_info="Intel UHD Graphics 770 (QuickSync)",
                    ssh_user="homelab",
                    ssh_port=22,
                    ssh_auth_type="key",
                    ssh_key_path="~/.ssh/id_rsa",
                    deploy_dir="/opt/homelab",
                    is_portainer_server=True,
                    notes="Primary storage array & hardware transcoding for Jellyfin."
                ),
                Node(
                    id="node-ubuntu-2",
                    name="Ubuntu Server 02 (Core Services & Database)",
                    hostname="192.168.1.102",
                    os_type="ubuntu",
                    cpu_cores=4,
                    ram_gb=16.0,
                    disk_gb=1000.0,
                    has_gpu=False,
                    gpu_info="None",
                    ssh_user="homelab",
                    ssh_port=22,
                    ssh_auth_type="key",
                    ssh_key_path="~/.ssh/id_rsa",
                    deploy_dir="/opt/homelab",
                    is_portainer_server=False,
                    notes="Dedicated database node running PostgreSQL with pgvector."
                ),
                Node(
                    id="node-popos",
                    name="Pop!_OS Workstation (AI & High-Compute)",
                    hostname="192.168.1.103",
                    os_type="pop_os",
                    cpu_cores=12,
                    ram_gb=64.0,
                    disk_gb=2000.0,
                    has_gpu=True,
                    gpu_info="NVIDIA GeForce RTX 4070 (CUDA 12.x)",
                    ssh_user="homelab",
                    ssh_port=22,
                    ssh_auth_type="key",
                    ssh_key_path="~/.ssh/id_rsa",
                    deploy_dir="/home/homelab/homelab",
                    is_portainer_server=False,
                    notes="High compute & GPU node hosting LightRAG graph indexing."
                ),
                Node(
                    id="node-wsl",
                    name="Windows WSL2 (Dev & Secondary Services)",
                    hostname="192.168.1.104",
                    os_type="windows_wsl",
                    cpu_cores=8,
                    ram_gb=16.0,
                    disk_gb=500.0,
                    has_gpu=False,
                    gpu_info="None",
                    ssh_user="user",
                    ssh_port=2222,
                    ssh_auth_type="password",
                    deploy_dir="/home/user/homelab",
                    is_portainer_server=False,
                    notes="WSL2 instance on Windows desktop for search (SearXNG) and secondary dev stacks."
                )
            ]
            for n in initial_nodes:
                await db.execute("""
                    INSERT INTO nodes (
                        id, name, hostname, os_type, cpu_cores, ram_gb, disk_gb,
                        has_gpu, gpu_info, ssh_user, ssh_port, ssh_auth_type,
                        ssh_key_path, ssh_password, deploy_dir, is_portainer_server,
                        status, docker_version, containers_running, notes
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    n.id, n.name, n.hostname, n.os_type, n.cpu_cores, n.ram_gb, n.disk_gb,
                    1 if n.has_gpu else 0, n.gpu_info, n.ssh_user, n.ssh_port, n.ssh_auth_type,
                    n.ssh_key_path, n.ssh_password, n.deploy_dir, 1 if n.is_portainer_server else 0,
                    n.status, n.docker_version, n.containers_running, n.notes
                ))
            await db.commit()

        # Seed initial allocations if empty
        cursor = await db.execute("SELECT COUNT(*) as count FROM allocations")
        row = await cursor.fetchone()
        if row and row["count"] == 0:
            # Default sensible placement based on hardware
            default_placements = {
                "jellyfin": "node-ubuntu-1",       # Intel QuickSync transcoding + media storage
                "jellyseerr": "node-ubuntu-1",     # Next to Jellyfin
                "radarr": "node-ubuntu-1",         # Media storage access
                "sonarr": "node-ubuntu-1",         # Media storage access
                "prowlarr": "node-ubuntu-1",       # Arr indexer
                "bazarr": "node-ubuntu-1",         # Subtitle scraper
                "qbittorrent": "node-ubuntu-1",    # Download client
                "portainer-server": "node-ubuntu-1",# Central Portainer CE Server

                "postgresql": "node-ubuntu-2",     # Dedicated DB node
                "vaultwarden": "node-ubuntu-2",    # High availability privacy service
                "portainer-agent": "node-ubuntu-2",# Agent on worker node 2

                "lightrag": "node-popos",          # GPU node with RTX 4070 & 64GB RAM

                "searxng": "node-wsl",             # WSL2 search engine
            }

            for svc in DEFAULT_CATALOG:
                target_node = default_placements.get(svc.id, "node-ubuntu-1")
                await db.execute("""
                    INSERT INTO allocations (service_id, node_id, enabled, port_overrides, env_overrides, volume_overrides)
                    VALUES (?, ?, ?, ?, ?, ?)
                """, (svc.id, target_node, 1 if svc.default_enabled else 0, "{}", "{}", "{}"))
            await db.commit()

    finally:
        await db.close()

async def get_all_nodes() -> List[Node]:
    db = await get_db()
    try:
        cursor = await db.execute("SELECT * FROM nodes ORDER BY name ASC")
        rows = await cursor.fetchall()
        result = []
        for r in rows:
            result.append(Node(
                id=r["id"],
                name=r["name"],
                hostname=r["hostname"],
                os_type=r["os_type"],
                cpu_cores=r["cpu_cores"],
                ram_gb=r["ram_gb"],
                disk_gb=r["disk_gb"],
                has_gpu=bool(r["has_gpu"]),
                gpu_info=r["gpu_info"],
                ssh_user=r["ssh_user"],
                ssh_port=r["ssh_port"],
                ssh_auth_type=r["ssh_auth_type"],
                ssh_key_path=r["ssh_key_path"],
                ssh_password=r["ssh_password"],
                deploy_dir=r["deploy_dir"],
                is_portainer_server=bool(r["is_portainer_server"]),
                status=r["status"],
                docker_version=r["docker_version"],
                containers_running=r["containers_running"],
                last_checked=r["last_checked"],
                notes=r["notes"] or ""
            ))
        return result
    finally:
        await db.close()

async def get_node_by_id(node_id: str) -> Optional[Node]:
    db = await get_db()
    try:
        cursor = await db.execute("SELECT * FROM nodes WHERE id = ?", (node_id,))
        r = await cursor.fetchone()
        if not r:
            return None
        return Node(
            id=r["id"],
            name=r["name"],
            hostname=r["hostname"],
            os_type=r["os_type"],
            cpu_cores=r["cpu_cores"],
            ram_gb=r["ram_gb"],
            disk_gb=r["disk_gb"],
            has_gpu=bool(r["has_gpu"]),
            gpu_info=r["gpu_info"],
            ssh_user=r["ssh_user"],
            ssh_port=r["ssh_port"],
            ssh_auth_type=r["ssh_auth_type"],
            ssh_key_path=r["ssh_key_path"],
            ssh_password=r["ssh_password"],
            deploy_dir=r["deploy_dir"],
            is_portainer_server=bool(r["is_portainer_server"]),
            status=r["status"],
            docker_version=r["docker_version"],
            containers_running=r["containers_running"],
            last_checked=r["last_checked"],
            notes=r["notes"] or ""
        )
    finally:
        await db.close()

async def save_node(node: Node) -> Node:
    db = await get_db()
    try:
        await db.execute("""
            INSERT INTO nodes (
                id, name, hostname, os_type, cpu_cores, ram_gb, disk_gb,
                has_gpu, gpu_info, ssh_user, ssh_port, ssh_auth_type,
                ssh_key_path, ssh_password, deploy_dir, is_portainer_server,
                status, docker_version, containers_running, last_checked, notes
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                name=excluded.name,
                hostname=excluded.hostname,
                os_type=excluded.os_type,
                cpu_cores=excluded.cpu_cores,
                ram_gb=excluded.ram_gb,
                disk_gb=excluded.disk_gb,
                has_gpu=excluded.has_gpu,
                gpu_info=excluded.gpu_info,
                ssh_user=excluded.ssh_user,
                ssh_port=excluded.ssh_port,
                ssh_auth_type=excluded.ssh_auth_type,
                ssh_key_path=excluded.ssh_key_path,
                ssh_password=excluded.ssh_password,
                deploy_dir=excluded.deploy_dir,
                is_portainer_server=excluded.is_portainer_server,
                status=excluded.status,
                docker_version=excluded.docker_version,
                containers_running=excluded.containers_running,
                last_checked=excluded.last_checked,
                notes=excluded.notes
        """, (
            node.id, node.name, node.hostname, node.os_type, node.cpu_cores, node.ram_gb, node.disk_gb,
            1 if node.has_gpu else 0, node.gpu_info, node.ssh_user, node.ssh_port, node.ssh_auth_type,
            node.ssh_key_path, node.ssh_password, node.deploy_dir, 1 if node.is_portainer_server else 0,
            node.status, node.docker_version, node.containers_running, node.last_checked, node.notes
        ))
        await db.commit()
        return node
    finally:
        await db.close()

async def delete_node(node_id: str) -> bool:
    db = await get_db()
    try:
        await db.execute("DELETE FROM nodes WHERE id = ?", (node_id,))
        await db.execute("UPDATE allocations SET node_id = NULL WHERE node_id = ?", (node_id,))
        await db.commit()
        return True
    finally:
        await db.close()

async def get_all_allocations() -> List[ServiceAllocation]:
    db = await get_db()
    try:
        cursor = await db.execute("SELECT * FROM allocations")
        rows = await cursor.fetchall()
        result = []
        for r in rows:
            port_ov = json.loads(r["port_overrides"] or "{}")
            # Convert string keys back to int
            port_ov_int = {int(k): int(v) for k, v in port_ov.items()} if port_ov else {}
            result.append(ServiceAllocation(
                service_id=r["service_id"],
                node_id=r["node_id"],
                enabled=bool(r["enabled"]),
                port_overrides=port_ov_int,
                env_overrides=json.loads(r["env_overrides"] or "{}"),
                volume_overrides=json.loads(r["volume_overrides"] or "{}")
            ))
        return result
    finally:
        await db.close()

async def save_allocation(allocation: ServiceAllocation):
    db = await get_db()
    try:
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
            json.dumps(allocation.volume_overrides)
        ))
        await db.commit()
    finally:
        await db.close()

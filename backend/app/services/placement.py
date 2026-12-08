"""
Gathers what is already on the nodes for the auto placement planner.

Two sources, both optional:
- Insights metric history (last 24 h): each node's real memory, CPU, disk and uptime, and each
  container's memory and CPU.
- A live `docker ps` on every node: which containers run right now, their images and the host
  ports they bind. When a node can't be listed, the containers in its latest Insights sample
  stand in (without ports).
"""
import asyncio
import time
from typing import Dict, List, Optional, Tuple

from app import database as db
from app.models import ContainerInfo, Node
from app.services import docker_ops
from app.services import executor as ex
from app.services.planner import NodeObservation, ObservedContainer, PlacementContext, parse_docker_ports

WINDOW_SECONDS = 24 * 3600
LIVE_TIMEOUT = 10
# Metrics older than this don't describe the node as it is now.
STALE_SECONDS = 15 * 60


def _list(node: Node) -> List[ContainerInfo]:
    return docker_ops.list_containers(node, include_stopped=False)


async def _live(node: Node) -> Tuple[Optional[List[ContainerInfo]], Optional[str], Optional[bool]]:
    """(containers, error, reachable)."""
    try:
        return await asyncio.wait_for(asyncio.to_thread(_list, node), timeout=LIVE_TIMEOUT), None, True
    except asyncio.TimeoutError:
        return None, "timed out", False
    except ex.ExecutorError as e:
        return None, str(e)[:160], False
    except docker_ops.DockerError as e:
        return None, str(e)[:160], True
    except Exception as e:  # noqa: BLE001 - one bad node must not break planning
        return None, str(e)[:160], None


async def gather_context(nodes: List[Node], live: bool = True, now: Optional[float] = None) -> PlacementContext:
    now = now or time.time()
    since = int(now - WINDOW_SECONDS)
    nodes = [n for n in nodes if n.os_type != "windows"]
    node_stats = await db.placement_node_stats(since)
    ctr_rows = await db.placement_container_stats(since)
    ctr_stats: Dict[Tuple[str, str], Dict] = {(r["node_id"], r["name"]): r for r in ctr_rows}

    ctx = PlacementContext()
    for r in ctr_rows:
        if r.get("mem_avg") is not None:
            ctx.service_memory[r["name"]] = max(ctx.service_memory.get(r["name"], 0.0), float(r["mem_avg"]))

    lives = await asyncio.gather(*(_live(n) for n in nodes)) if live else [(None, None, None)] * len(nodes)

    no_metrics, stale, unlisted = [], [], []
    for node, (containers, error, reachable) in zip(nodes, lives):
        stats = node_stats.get(node.id) or {}
        obs = NodeObservation()
        last_ts = stats.get("last_ts")
        fresh = last_ts is not None and now - last_ts <= STALE_SECONDS
        if stats.get("samples"):
            obs.source = "metrics"
            obs.uptime = stats.get("uptime")
            obs.cpu_avg = stats.get("cpu_avg")
            obs.cpu_peak = stats.get("cpu_peak")
            obs.mem_total_mb = stats.get("last_mem_total") or stats.get("mem_total")
            # The 24 h average, or the latest reading when the node is busier than usual now.
            mem = [m for m in (stats.get("mem_avg"), stats.get("last_mem_used") if fresh else None) if m is not None]
            obs.mem_used_mb = max(mem) if mem else None
            obs.disk_used_gb = stats.get("disk_used_gb")
            obs.disk_total_gb = stats.get("disk_total_gb")
            if not fresh:
                stale.append(node.name)
        else:
            no_metrics.append(node.name)

        if reachable is not None:
            obs.reachable = reachable
        elif fresh and stats.get("last_reachable") is not None:
            obs.reachable = bool(stats["last_reachable"])

        if containers is not None:
            if obs.source == "spec":
                obs.source = "live"
            for c in containers:
                if c.state != "running":
                    continue
                s = ctr_stats.get((node.id, c.name)) or {}
                obs.containers.append(ObservedContainer(
                    name=c.name, image=c.image, ports=parse_docker_ports(c.ports),
                    compose_project=c.compose_project, compose_service=c.compose_service,
                    mem_mb=s.get("mem_avg"), mem_peak_mb=s.get("mem_peak"), cpu_percent=s.get("cpu_avg"),
                ))
        else:
            if live:
                unlisted.append(f"{node.name} ({error})" if error else node.name)
            # Fall back to what the latest metrics sample saw running.
            if fresh:
                for (nid, name), s in ctr_stats.items():
                    if nid == node.id and s.get("last_ts") == last_ts:
                        obs.containers.append(ObservedContainer(
                            name=name, mem_mb=s.get("mem_avg"), mem_peak_mb=s.get("mem_peak"),
                            cpu_percent=s.get("cpu_avg")))
        ctx.nodes[node.id] = obs

    if no_metrics:
        ctx.notes.append("No Insights metrics yet for " + ", ".join(no_metrics)
                         + ", so their free RAM is estimated from node specs and catalog minimums.")
    if stale:
        ctx.notes.append("Metrics are older than 15 minutes for " + ", ".join(stale)
                         + "; the 24 h averages were used.")
    if unlisted:
        ctx.notes.append("Couldn't list running containers on " + "; ".join(unlisted)
                         + ". Ports in use there are unknown.")
    return ctx

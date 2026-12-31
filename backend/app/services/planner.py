import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple

from app.models import (
    AutoOptimizeResult,
    Node,
    NodePlacementSummary,
    NodeResourceUsage,
    PlacementAlternative,
    PlacementFactor,
    PlanRecommendation,
    PlanValidation,
    ServiceAllocation,
    ServiceTemplate,
)
from app.services import packs

# Keep a slice of every node's RAM for the OS and Docker itself.
RAM_RESERVE_FRACTION = 0.1


def gpu_accelerates(svc: ServiceTemplate, node: Node) -> bool:
    """True when the node has a GPU this service can use."""
    if not node.has_gpu or node.gpu_vendor == "none":
        return False
    pref = svc.preferred_gpu_type
    if pref == "any":
        return True
    if pref == "nvidia":
        return node.gpu_vendor == "nvidia"
    if pref == "intel_quicksync":
        return node.gpu_vendor == "intel"
    if pref == "amd":
        return node.gpu_vendor == "amd"
    return svc.requires_gpu


def _host_ports(svc: ServiceTemplate, alloc: Optional[ServiceAllocation]) -> Set[Tuple[int, str]]:
    overrides = alloc.port_overrides if alloc else {}
    return {(overrides.get(p.container, p.host), p.protocol.lower()) for p in svc.default_ports}


def _shared_host_paths(svc: ServiceTemplate) -> Set[str]:
    """Absolute host paths (e.g. /media/movies) - relative ones are per-stack."""
    return {v.host_path for v in svc.storage_requirements
            if v.host_path.startswith("/") and not v.host_path.startswith("/var/")}


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

def check_port_conflicts(
    nodes: List[Node], allocations: List[ServiceAllocation], catalog: Dict[str, ServiceTemplate]
) -> List[dict]:
    conflicts = []
    node_ports: Dict[str, Dict[Tuple[int, str], Tuple[str, str]]] = {n.id: {} for n in nodes}

    for alloc in allocations:
        if not alloc.enabled or not alloc.node_id:
            continue
        svc = catalog.get(alloc.service_id)
        if not svc:
            continue
        ports = node_ports.setdefault(alloc.node_id, {})
        for host_port, proto in _host_ports(svc, alloc):
            key = (host_port, proto)
            if key in ports and ports[key][0] != alloc.service_id:
                other_name = ports[key][1]
                conflicts.append({
                    "node_id": alloc.node_id,
                    "port": host_port,
                    "protocol": proto,
                    "service1": other_name,
                    "service2": svc.name,
                    "message": (
                        f"Port collision on port {host_port}/{proto.upper()}: '{other_name}' and "
                        f"'{svc.name}' both bind to port {host_port}/{proto.upper()} on this host."
                    ),
                })
            else:
                ports[key] = (alloc.service_id, svc.name)
    return conflicts


def calculate_node_usage(
    nodes: List[Node], allocations: List[ServiceAllocation], catalog: Dict[str, ServiceTemplate]
) -> Dict[str, NodeResourceUsage]:
    usage_map: Dict[str, NodeResourceUsage] = {
        n.id: NodeResourceUsage(
            node_id=n.id,
            allocated_ram_mb=0,
            total_ram_mb=int(n.ram_gb * 1024),
            ram_usage_percent=0.0,
            allocated_cpu_cores=0.0,
            total_cpu_cores=n.cpu_cores,
            cpu_usage_percent=0.0,
            services_count=0,
            service_names=[],
        )
        for n in nodes
    }

    for alloc in allocations:
        if not alloc.enabled or not alloc.node_id:
            continue
        svc = catalog.get(alloc.service_id)
        if not svc or alloc.node_id not in usage_map:
            continue
        u = usage_map[alloc.node_id]
        u.allocated_ram_mb += svc.min_ram_mb
        u.allocated_cpu_cores += svc.min_cpu_cores
        u.services_count += 1
        u.service_names.append(svc.name)

    for u in usage_map.values():
        if u.total_ram_mb > 0:
            u.ram_usage_percent = round((u.allocated_ram_mb / u.total_ram_mb) * 100, 1)
        if u.total_cpu_cores > 0:
            u.cpu_usage_percent = round((u.allocated_cpu_cores / u.total_cpu_cores) * 100, 1)
    return usage_map


def validate_plan(
    nodes: List[Node], allocations: List[ServiceAllocation], catalog: Dict[str, ServiceTemplate]
) -> PlanValidation:
    errors: List[str] = []
    warnings: List[str] = []
    node_map = {n.id: n for n in nodes}

    conflicts = check_port_conflicts(nodes, allocations, catalog)
    errors.extend(c["message"] for c in conflicts)

    usage = calculate_node_usage(nodes, allocations, catalog)
    for node_id, u in usage.items():
        node_name = node_map[node_id].name
        if u.ram_usage_percent > 100:
            errors.append(
                f"Node '{node_name}' is overcommitted on RAM: {u.allocated_ram_mb}MB allocated vs "
                f"{u.total_ram_mb}MB total ({u.ram_usage_percent}%)."
            )
        elif u.ram_usage_percent > 85:
            warnings.append(f"Node '{node_name}' has high RAM allocation: {u.ram_usage_percent}%.")
        if u.cpu_usage_percent > 100:
            warnings.append(
                f"Node '{node_name}' CPU cores are overcommitted: {u.allocated_cpu_cores:.1f} cores vs "
                f"{u.total_cpu_cores} physical cores."
            )

    active = {a.service_id: a for a in allocations if a.enabled and a.node_id in node_map}
    for alloc in allocations:
        svc = catalog.get(alloc.service_id)
        if not svc or not alloc.enabled:
            continue
        if not alloc.node_id:
            warnings.append(f"Service '{svc.name}' is enabled but not assigned to a node.")
            continue
        node = node_map.get(alloc.node_id)
        if not node:
            warnings.append(f"Service '{svc.name}' is assigned to a node that no longer exists.")
            continue

        if svc.requires_gpu and not gpu_accelerates(svc, node):
            wanted = svc.preferred_gpu_type if svc.preferred_gpu_type != "none" else "any"
            errors.append(f"Service '{svc.name}' requires a GPU ({wanted}), but node '{node.name}' has none compatible.")
        elif svc.preferred_gpu_type != "none" and not gpu_accelerates(svc, node):
            warnings.append(
                f"Service '{svc.name}' performs best with GPU acceleration ({svc.preferred_gpu_type}), "
                f"but node '{node.name}' has no compatible GPU - it will run on CPU."
            )
        if svc.min_vram_mb and node.gpu_vram_gb and node.gpu_vram_gb * 1024 < svc.min_vram_mb:
            warnings.append(
                f"Service '{svc.name}' wants ~{svc.min_vram_mb / 1024:.0f} GB VRAM but '{node.name}' has "
                f"{node.gpu_vram_gb:g} GB - choose a smaller model."
            )
        if svc.always_on and node.os_type == "windows_wsl":
            warnings.append(f"Service '{svc.name}' should run on an always-on host, but '{node.name}' is a WSL desktop.")

        for dep in svc.dependencies:
            if dep not in active:
                dep_name = catalog[dep].name if dep in catalog else dep
                warnings.append(f"Service '{svc.name}' depends on '{dep_name}', which is not deployed.")

    warnings.extend(packs.split_warnings(catalog, allocations))

    return PlanValidation(
        is_valid=not errors,
        errors=errors,
        warnings=warnings,
        node_usage=usage,
        port_conflicts=conflicts,
    )


# ---------------------------------------------------------------------------
# What is already on the nodes
# ---------------------------------------------------------------------------

@dataclass
class ObservedContainer:
    """A container running on a node, from `docker ps` and/or Insights samples."""
    name: str
    image: str = ""
    ports: Set[Tuple[int, str]] = field(default_factory=set)
    compose_project: Optional[str] = None
    compose_service: Optional[str] = None
    mem_mb: Optional[float] = None       # average over the metrics window
    mem_peak_mb: Optional[float] = None
    cpu_percent: Optional[float] = None  # average, % of one core as docker stats reports it


@dataclass
class NodeObservation:
    """Measured state of a node. Any field may be unknown (None)."""
    reachable: Optional[bool] = None
    source: str = "spec"  # metrics | live | spec
    mem_used_mb: Optional[float] = None
    mem_total_mb: Optional[float] = None
    cpu_avg: Optional[float] = None   # % of the whole node
    cpu_peak: Optional[float] = None
    disk_used_gb: Optional[float] = None
    disk_total_gb: Optional[float] = None
    uptime: Optional[float] = None    # share of samples reachable, 0..1
    containers: List[ObservedContainer] = field(default_factory=list)


@dataclass
class PlacementContext:
    nodes: Dict[str, NodeObservation] = field(default_factory=dict)
    # Container name -> memory it used when it last ran anywhere (MB).
    service_memory: Dict[str, float] = field(default_factory=dict)
    notes: List[str] = field(default_factory=list)


_PORT_RE = re.compile(r"(?:^|[\s,])(?:[0-9.]+|\[[^\]]*\]|::)?:(\d+)(?:-(\d+))?->\d+(?:-\d+)?/(\w+)")


def parse_docker_ports(text: str) -> Set[Tuple[int, str]]:
    """Host ports from `docker ps` Ports, e.g. "0.0.0.0:8096->8096/tcp, [::]:8096->8096/tcp, 7359/udp"."""
    ports: Set[Tuple[int, str]] = set()
    for m in _PORT_RE.finditer(text or ""):
        first = int(m.group(1))
        last = int(m.group(2) or first)
        for p in range(first, min(last, first + 1000) + 1):
            ports.add((p, m.group(3).lower()))
    return ports


def _image_repo(image: str) -> str:
    ref = (image or "").split("@", 1)[0].lower()
    last = ref.rsplit("/", 1)[-1]
    if ":" in last:
        ref = ref[: len(ref) - len(last)] + last.split(":", 1)[0]
    for prefix in ("docker.io/", "index.docker.io/", "registry-1.docker.io/"):
        if ref.startswith(prefix):
            ref = ref[len(prefix):]
    if ref.startswith("library/"):
        ref = ref[len("library/"):]
    return ref


def compose_project_for(node: Node) -> str:
    """The project name Compose gives HomeOrch's stack: the deploy dir's name, normalized."""
    base = (node.deploy_dir or "").rstrip("/").rsplit("/", 1)[-1].lower()
    return re.sub(r"[^a-z0-9_-]", "", base)


def match_service(c: ObservedContainer, catalog: Dict[str, ServiceTemplate]) -> Optional[str]:
    """The catalog service a running container is, if any: by container name (HomeOrch names
    containers after the service), Compose service name, then image."""
    if c.name in catalog:
        return c.name
    if c.compose_service and c.compose_service in catalog:
        return c.compose_service
    repo = _image_repo(c.image)
    if not repo:
        return None
    for svc in catalog.values():
        if svc.build:
            continue  # built locally under a HomeOrch tag; the name check covers it
        if c.compose_service and svc.category == "database":
            # A database inside another app's Compose stack (service "db", image postgres)
            # belongs to that app, not to the shared catalog database.
            continue
        images = {svc.image, *svc.gpu_images.values()}
        if repo in {_image_repo(i) for i in images}:
            return svc.id
    return None


def _managed_by_homeorch(c: ObservedContainer, node: Node, service_id: str) -> bool:
    if c.name != service_id:
        return False
    return c.compose_project is None or c.compose_project == compose_project_for(node)


# ---------------------------------------------------------------------------
# Auto placement
# ---------------------------------------------------------------------------

@dataclass
class _Running:
    node: Node
    container: ObservedContainer
    managed: bool


@dataclass
class _State:
    catalog: Dict[str, ServiceTemplate]
    obs: Dict[str, NodeObservation]
    free_ram: Dict[str, float]
    measured_ram: Dict[str, bool]
    free_cpu: Dict[str, Optional[float]]
    ports_used: Dict[str, Dict[Tuple[int, str], str]]  # node -> port -> who holds it
    placed: Dict[str, str]                              # service id -> node id
    running_where: Dict[str, str]                       # service id -> node id, running ones only
    gpu_demand: bool


def _gb(mb: float) -> str:
    return f"{mb / 1024:.1f} GB"


def _demand_mb(svc: ServiceTemplate, ctx: PlacementContext) -> Tuple[float, bool]:
    seen = ctx.service_memory.get(svc.id)
    if seen and seen > svc.min_ram_mb:
        return seen, True
    return float(svc.min_ram_mb), False


def _score(svc: ServiceTemplate, node: Node, st: _State, demand_mb: float) -> Tuple[float, List[PlacementFactor]]:
    score = 0.0
    f: List[PlacementFactor] = []

    def add(points: float, text: str, effect: Optional[str] = None) -> None:
        nonlocal score
        score += points
        f.append(PlacementFactor(text=text, effect=effect or ("good" if points > 0 else "bad" if points < 0 else "info")))

    obs = st.obs.get(node.id) or NodeObservation()

    if svc.id == "portainer-server" and node.is_portainer_server:
        return 200.0, [PlacementFactor(text="designated Portainer server node", effect="good")]
    if svc.id == "portainer-agent" and node.is_portainer_server:
        score -= 100

    if obs.reachable is False:
        add(-80, "unreachable at the last check")
    elif obs.uptime is not None and obs.uptime < 0.95 and svc.always_on:
        add(-15, f"online only {obs.uptime * 100:.0f}% of the last 24h")

    if gpu_accelerates(svc, node) and (svc.requires_gpu or svc.preferred_gpu_type != "none"):
        add(40, f"{node.gpu_vendor.upper()} GPU acceleration ({node.gpu_info})" if node.gpu_info
            else f"{node.gpu_vendor.upper()} GPU acceleration")
        if svc.min_vram_mb and node.gpu_vram_gb:
            if node.gpu_vram_gb * 1024 >= svc.min_vram_mb:
                score += 10
            else:
                add(-30, f"only {node.gpu_vram_gb:g} GB VRAM (wants ~{svc.min_vram_mb / 1024:.0f} GB)")
    elif node.has_gpu and st.gpu_demand and svc.preferred_gpu_type == "none" and svc.min_ram_mb >= 1024:
        add(-8, "keeps the GPU node free for GPU work")

    remaining = st.free_ram[node.id] - demand_mb
    total = max((obs.mem_total_mb or node.ram_gb * 1024), 1)
    basis = "measured" if st.measured_ram[node.id] else "estimated"
    if remaining < 0:
        add(-60, f"would run out of RAM ({_gb(max(st.free_ram[node.id], 0))} free, needs {_gb(demand_mb)}, {basis})")
    else:
        points = 15 * (remaining / total)
        score += points
        f.append(PlacementFactor(text=f"{_gb(remaining)} RAM left after it ({basis})",
                                 effect="good" if remaining / total >= 0.25 else "info"))

    free_cpu = st.free_cpu[node.id]
    if free_cpu is not None and obs.cpu_avg is not None:
        cores = max(node.cpu_cores, 1)
        left = free_cpu - svc.min_cpu_cores
        if left < 0:
            add(-20, f"CPU already busy (avg {obs.cpu_avg:.0f}% over 24h)")
        elif obs.cpu_avg >= 70:
            add(-8, f"CPU averages {obs.cpu_avg:.0f}% over 24h")
        else:
            score += 5 * (left / cores)
            if obs.cpu_avg < 30:
                f.append(PlacementFactor(text=f"CPU mostly idle (avg {obs.cpu_avg:.0f}%)", effect="good"))
        if obs.cpu_peak is not None and obs.cpu_peak >= 95 and left >= 0:
            f.append(PlacementFactor(text=f"CPU peaks at {obs.cpu_peak:.0f}%", effect="info"))

    if obs.disk_total_gb and obs.disk_used_gb is not None:
        free_gb = obs.disk_total_gb - obs.disk_used_gb
        frac = free_gb / obs.disk_total_gb
        heavy = bool(svc.storage_requirements)
        if free_gb < 10 or frac < 0.05:
            add(-40 - (10 if heavy else 0), f"disk almost full ({free_gb:.0f} GB free)")
        elif frac < 0.15:
            add(-12 - (8 if heavy else 0), f"disk getting full ({free_gb:.0f} GB free)")

    wanted = _host_ports(svc, None)
    clashes = sorted({(key[0], who) for key, who in st.ports_used[node.id].items()
                      if key in wanted and who != svc.id})
    if clashes:
        port, who = clashes[0]
        more = f" (+{len(clashes) - 1} more)" if len(clashes) > 1 else ""
        add(-50, f"port {port} already used by '{who}'{more}")

    for dep in svc.dependencies:
        if st.placed.get(dep) == node.id:
            name = st.catalog[dep].name if dep in st.catalog else dep
            add(12, f"next to {name}" + (" (already running)" if st.running_where.get(dep) == node.id else ""))
    for other_id, other_node in st.placed.items():
        other = st.catalog.get(other_id)
        if other_node != node.id or not other or other_id == svc.id:
            continue
        if svc.id in other.dependencies:
            add(12, f"serves {other.name}")
        shared = _shared_host_paths(svc) & _shared_host_paths(other)
        if shared:
            add(15, f"shares {sorted(shared)[0]} with {other.name}")

    if svc.always_on:
        if node.os_type == "windows_wsl":
            add(-20, "WSL desktop, not always on")
        else:
            add(5, "always-on Linux host")

    # Same text can come from several shared paths etc.; keep the first of each.
    seen: Set[str] = set()
    unique = [x for x in f if not (x.text in seen or seen.add(x.text))]
    return score, unique


def _node_summary(node: Node, obs: Optional[NodeObservation], unplanned: List[str]) -> NodePlacementSummary:
    if not obs:
        return NodePlacementSummary(node_id=node.id, node_name=node.name, mem_total_mb=node.ram_gb * 1024)
    ports = sorted({p for c in obs.containers for p, _ in c.ports})
    disk_free = (obs.disk_total_gb - obs.disk_used_gb) if obs.disk_total_gb and obs.disk_used_gb is not None else None
    return NodePlacementSummary(
        node_id=node.id,
        node_name=node.name,
        reachable=obs.reachable,
        source=obs.source if obs.source in ("metrics", "live", "spec") else "spec",
        mem_used_mb=round(obs.mem_used_mb, 1) if obs.mem_used_mb is not None else None,
        mem_total_mb=obs.mem_total_mb or node.ram_gb * 1024,
        cpu_avg_percent=round(obs.cpu_avg, 1) if obs.cpu_avg is not None else None,
        cpu_peak_percent=round(obs.cpu_peak, 1) if obs.cpu_peak is not None else None,
        disk_free_gb=round(disk_free, 1) if disk_free is not None else None,
        uptime_percent=round(obs.uptime * 100, 1) if obs.uptime is not None else None,
        containers=sorted(c.name for c in obs.containers),
        unplanned_services=unplanned,
        ports_in_use=ports[:50],
    )


def optimize_placement(
    nodes: List[Node],
    service_templates: List[ServiceTemplate],
    allocations: Optional[List[ServiceAllocation]] = None,
    context: Optional[PlacementContext] = None,
) -> AutoOptimizeResult:
    """Greedy placement of services onto nodes, starting from what already runs on them.

    Services already running stay where they are, and their containers' real memory, CPU and
    ports count against that node. Everything else running on a node (other stacks, containers
    started by hand) counts too, through the node's measured memory and CPU and its bound ports.
    The rest is placed hardware-hungry first; each candidate node is scored on reachability,
    GPU fit, RAM and CPU headroom, disk space, port collisions, dependency co-location, shared
    media volumes and always-on suitability.
    """
    ctx = context or PlacementContext()
    # Plain Windows nodes are reached for files only and can't run the Linux stack.
    nodes = [n for n in nodes if n.os_type != "windows"]
    if not nodes:
        return AutoOptimizeResult(recommendations=[], notes=list(ctx.notes))
    catalog = {s.id: s for s in service_templates}
    allocations = allocations or []
    alloc_by_id = {a.service_id: a for a in allocations}

    enabled_ids = {a.service_id for a in allocations if a.enabled and a.service_id in catalog}
    targets = [s for s in service_templates if s.id in enabled_ids] if enabled_ids \
        else [s for s in service_templates if s.default_enabled]
    target_ids = {s.id for s in targets}

    # Where each catalog service already runs.
    running: Dict[str, List[_Running]] = {}
    for node in nodes:
        for c in (ctx.nodes.get(node.id) or NodeObservation()).containers:
            sid = match_service(c, catalog)
            if sid:
                adopted = alloc_by_id.get(sid)
                known = bool(adopted and not adopted.managed and adopted.node_id == node.id
                             and adopted.container_name == c.name)
                running.setdefault(sid, []).append(_Running(node, c, known or _managed_by_homeorch(c, node, sid)))

    obs_map = {n.id: ctx.nodes.get(n.id) or NodeObservation() for n in nodes}
    free_ram: Dict[str, float] = {}
    measured: Dict[str, bool] = {}
    free_cpu: Dict[str, Optional[float]] = {}
    ports_used: Dict[str, Dict[Tuple[int, str], str]] = {}
    for node in nodes:
        obs = obs_map[node.id]
        total = obs.mem_total_mb or node.ram_gb * 1024
        usable = total * (1 - RAM_RESERVE_FRACTION)
        if obs.mem_used_mb is not None:
            free_ram[node.id] = usable - obs.mem_used_mb
            measured[node.id] = True
        else:
            # No measurement: charge what we know is running at its catalog minimum.
            known = sum(catalog[sid].min_ram_mb for sid, rs in running.items() for r in rs if r.node.id == node.id)
            free_ram[node.id] = usable - known
            measured[node.id] = False
        free_cpu[node.id] = node.cpu_cores * (1 - obs.cpu_avg / 100) if obs.cpu_avg is not None else None
        held: Dict[Tuple[int, str], str] = {}
        for c in obs.containers:
            for p in c.ports:
                held.setdefault(p, match_service(c, catalog) or c.name)
        ports_used[node.id] = held

    gpu_demand = any(s.requires_gpu or s.preferred_gpu_type != "none" for s in targets)
    st = _State(catalog=catalog, obs=obs_map, free_ram=free_ram, measured_ram=measured, free_cpu=free_cpu,
                ports_used=ports_used, placed={}, running_where={}, gpu_demand=gpu_demand)
    node_by_id = {n.id: n for n in nodes}
    recommendations: List[PlanRecommendation] = []

    # 1. Keep running services where they are.
    for sid, instances in running.items():
        alloc = alloc_by_id.get(sid)
        planned_node = alloc.node_id if alloc else None
        instances.sort(key=lambda r: (not r.managed, r.node.id != planned_node))
        keep = instances[0]
        st.placed[sid] = keep.node.id
        st.running_where[sid] = keep.node.id
        svc = catalog[sid]
        for p in _host_ports(svc, alloc):
            st.ports_used[keep.node.id].setdefault(p, sid)
        if sid not in target_ids:
            continue
        c = keep.container
        usage = []
        if c.mem_mb is not None:
            usage.append(f"~{c.mem_mb:.0f} MB RAM")
        if c.cpu_percent is not None:
            usage.append(f"{c.cpu_percent:.0f}% CPU")
        factors = [PlacementFactor(
            text=f"already running here as '{c.name}'" + (f" ({', '.join(usage)} over 24h)" if usage else ""),
            effect="good")]
        warnings: List[str] = []
        if planned_node and planned_node != keep.node.id and planned_node in node_by_id:
            factors.append(PlacementFactor(
                text=f"your plan had it on '{node_by_id[planned_node].name}', but it runs here", effect="info"))
        for other in instances[1:]:
            warnings.append(f"A second copy runs on '{other.node.name}' as '{other.container.name}'. "
                            "Stop one of them unless you meant to run two.")
        if not keep.managed:
            if c.name == sid:
                warnings.append(f"The container '{c.name}' on '{keep.node.name}' was not started by HomeOrch "
                                f"(Compose project '{c.compose_project}'). Deploying HomeOrch's stack there "
                                "will clash with its name; remove it first or keep this service disabled.")
            else:
                warnings.append(f"'{svc.name}' already runs on '{keep.node.name}' as '{c.name}', outside HomeOrch. "
                                "Deploying HomeOrch's stack there would start a second copy; stop the "
                                "existing one first or keep this service disabled.")
        if keep.node.id in obs_map and obs_map[keep.node.id].reachable is False:
            warnings.append(f"'{keep.node.name}' was unreachable at the last check.")
        recommendations.append(PlanRecommendation(
            service_id=sid,
            recommended_node_id=keep.node.id,
            reason=f"Kept on '{keep.node.name}': already running there"
                   + (f" ({', '.join(usage)})" if usage else "") + ".",
            confidence=0.95 if not warnings else 0.8,
            action="keep",
            current_node_id=planned_node,
            factors=factors,
            warnings=warnings,
        ))

    # 2. Place the rest, hardware-hungry first.
    todo = [s for s in targets if s.id not in st.placed]
    todo.sort(key=lambda s: (
        not s.requires_gpu,
        s.preferred_gpu_type == "none",
        s.id != "portainer-server",
        -s.min_ram_mb,
    ))
    for svc in todo:
        demand, from_history = _demand_mb(svc, ctx)
        candidates = []
        for node in nodes:
            if svc.requires_gpu and not gpu_accelerates(svc, node):
                continue
            score, factors = _score(svc, node, st, demand)
            candidates.append((score, node, factors))
        if not candidates:
            continue  # nothing can run it (e.g. needs a GPU no node has)

        candidates.sort(key=lambda c: c[0], reverse=True)
        best_score, best, factors = candidates[0]
        margin = best_score - candidates[1][0] if len(candidates) > 1 else 50.0
        confidence = round(max(0.5, min(0.99, 0.6 + margin / 100)), 2)
        good = [x.text for x in factors if x.effect == "good"]
        reason = f"Placed on '{best.name}': " + (", ".join(good[:3]) if good else "best available resource headroom") + "."
        if from_history:
            factors = factors + [PlacementFactor(
                text=f"sized at ~{demand:.0f} MB RAM, what it used when it last ran", effect="info")]

        warnings = []
        for dep in svc.dependencies:
            if dep not in st.placed and dep not in target_ids:
                warnings.append(f"Depends on '{catalog[dep].name if dep in catalog else dep}', "
                                "which is neither running nor in the plan.")
        bad = [x.text for x in factors if x.effect == "bad"]
        if best_score < 0 and bad:
            warnings.append("No node is a good fit: " + "; ".join(bad[:2]) + ".")

        alternatives = []
        for score, node, nf in candidates[1:3]:
            lost = next((x.text for x in nf if x.effect == "bad"), "")
            alternatives.append(PlacementAlternative(node_id=node.id, node_name=node.name,
                                                     score=round(score, 1), summary=lost))

        st.free_ram[best.id] -= demand
        if st.free_cpu[best.id] is not None:
            st.free_cpu[best.id] -= svc.min_cpu_cores
        for p in _host_ports(svc, None):
            st.ports_used[best.id].setdefault(p, svc.id)
        st.placed[svc.id] = best.id
        alloc = alloc_by_id.get(svc.id)
        recommendations.append(PlanRecommendation(
            service_id=svc.id,
            recommended_node_id=best.id,
            reason=reason,
            confidence=confidence,
            action="place",
            current_node_id=alloc.node_id if alloc else None,
            factors=factors,
            alternatives=alternatives,
            warnings=warnings,
        ))

    # Recommendations follow catalog order, so the list reads the same each time.
    order = {s.id: i for i, s in enumerate(service_templates)}
    recommendations.sort(key=lambda r: order.get(r.service_id, 0))

    summaries = []
    for node in nodes:
        unplanned = sorted({catalog[sid].name for sid, rs in running.items() for r in rs
                            if r.node.id == node.id and sid not in target_ids})
        summaries.append(_node_summary(node, ctx.nodes.get(node.id), unplanned))
    return AutoOptimizeResult(recommendations=recommendations, nodes=summaries, notes=list(ctx.notes))


def auto_optimize_plan(
    nodes: List[Node],
    service_templates: List[ServiceTemplate],
    allocations: Optional[List[ServiceAllocation]] = None,
    context: Optional[PlacementContext] = None,
) -> List[PlanRecommendation]:
    return optimize_placement(nodes, service_templates, allocations, context).recommendations

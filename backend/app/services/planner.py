from typing import Dict, List, Optional, Set, Tuple

from app.models import (
    Node,
    NodeResourceUsage,
    PlanRecommendation,
    PlanValidation,
    ServiceAllocation,
    ServiceTemplate,
)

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

    return PlanValidation(
        is_valid=not errors,
        errors=errors,
        warnings=warnings,
        node_usage=usage,
        port_conflicts=conflicts,
    )


# ---------------------------------------------------------------------------
# Auto placement
# ---------------------------------------------------------------------------

def _score(
    svc: ServiceTemplate,
    node: Node,
    free_ram_mb: Dict[str, float],
    ports_used: Dict[str, Set[Tuple[int, str]]],
    placed: Dict[str, str],
    catalog: Dict[str, ServiceTemplate],
    gpu_demand: bool,
) -> Tuple[float, List[str]]:
    score = 0.0
    reasons: List[str] = []

    if svc.id == "portainer-server":
        if node.is_portainer_server:
            return 200.0, ["designated Portainer server node"]
    if svc.id == "portainer-agent" and node.is_portainer_server:
        score -= 100

    if gpu_accelerates(svc, node) and (svc.requires_gpu or svc.preferred_gpu_type != "none"):
        score += 40
        reasons.append(f"{node.gpu_vendor.upper()} GPU acceleration ({node.gpu_info})")
        if svc.min_vram_mb and node.gpu_vram_gb:
            if node.gpu_vram_gb * 1024 >= svc.min_vram_mb:
                score += 10
            else:
                score -= 30
    elif node.has_gpu and gpu_demand and svc.preferred_gpu_type == "none" and svc.min_ram_mb >= 1024:
        # Keep GPU boxes free for workloads that actually need them.
        score -= 8

    remaining = free_ram_mb[node.id] - svc.min_ram_mb
    total = max(node.ram_gb * 1024, 1)
    if remaining < 0:
        score -= 60
        reasons.append("would overcommit RAM")
    else:
        score += 15 * (remaining / total)

    if _host_ports(svc, None) & ports_used[node.id]:
        score -= 50
        reasons.append("port collision")

    for dep in svc.dependencies:
        if placed.get(dep) == node.id:
            score += 12
            reasons.append(f"next to {catalog[dep].name if dep in catalog else dep}")
    for other_id, other_node in placed.items():
        other = catalog.get(other_id)
        if other_node != node.id or not other:
            continue
        if svc.id in other.dependencies:
            score += 12
            reasons.append(f"serves {other.name}")
        shared = _shared_host_paths(svc) & _shared_host_paths(other)
        if shared:
            score += 15
            reasons.append(f"shares {sorted(shared)[0]} with {other.name}")

    if svc.always_on:
        if node.os_type == "windows_wsl":
            score -= 20
        else:
            score += 5
            reasons.append("always-on Linux host")

    return score, list(dict.fromkeys(reasons))


def auto_optimize_plan(
    nodes: List[Node],
    service_templates: List[ServiceTemplate],
    allocations: Optional[List[ServiceAllocation]] = None,
) -> List[PlanRecommendation]:
    """Greedy placement of services onto nodes.

    Hardware-hungry services are placed first; every candidate node is scored on
    GPU fit, RAM headroom, port collisions, dependency co-location, shared media
    volumes and always-on suitability.
    """
    if not nodes:
        return []
    catalog = {s.id: s for s in service_templates}

    enabled_ids = {a.service_id for a in (allocations or []) if a.enabled and a.service_id in catalog}
    targets = [s for s in service_templates if s.id in enabled_ids] if enabled_ids \
        else [s for s in service_templates if s.default_enabled]

    gpu_demand = any(s.requires_gpu or s.preferred_gpu_type != "none" for s in targets)
    targets.sort(key=lambda s: (
        not s.requires_gpu,
        s.preferred_gpu_type == "none",
        s.id != "portainer-server",
        -s.min_ram_mb,
    ))

    free_ram = {n.id: n.ram_gb * 1024 * (1 - RAM_RESERVE_FRACTION) for n in nodes}
    ports_used: Dict[str, Set[Tuple[int, str]]] = {n.id: set() for n in nodes}
    placed: Dict[str, str] = {}
    recommendations = []

    for svc in targets:
        candidates = []
        for node in nodes:
            if svc.requires_gpu and not gpu_accelerates(svc, node):
                continue
            score, reasons = _score(svc, node, free_ram, ports_used, placed, catalog, gpu_demand)
            candidates.append((score, node, reasons))
        if not candidates:
            continue  # nothing can run it (e.g. needs a GPU no node has)

        candidates.sort(key=lambda c: c[0], reverse=True)
        best_score, best, reasons = candidates[0]
        margin = best_score - candidates[1][0] if len(candidates) > 1 else 50.0
        confidence = round(max(0.5, min(0.99, 0.6 + margin / 100)), 2)
        reason = f"Placed on '{best.name}': " + (", ".join(reasons[:3]) if reasons else "best available resource headroom") + "."

        free_ram[best.id] -= svc.min_ram_mb
        ports_used[best.id] |= _host_ports(svc, None)
        placed[svc.id] = best.id
        recommendations.append(PlanRecommendation(
            service_id=svc.id,
            recommended_node_id=best.id,
            reason=reason,
            confidence=confidence,
        ))

    return recommendations

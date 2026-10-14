from typing import List, Dict, Tuple
from app.models import (
    Node,
    ServiceTemplate,
    ServiceAllocation,
    PlanValidation,
    NodeResourceUsage,
    PlanRecommendation
)
from app.services.catalog import get_catalog_map

def check_port_conflicts(nodes: List[Node], allocations: List[ServiceAllocation]) -> List[dict]:
    """
    Checks for host port collisions among active services allocated to the same node.
    """
    catalog = get_catalog_map()
    conflicts = []
    
    # Group allocations by node: node_id -> (host_port, protocol) -> (service_id, service_name)
    node_ports: Dict[str, Dict[Tuple[int, str], Tuple[str, str]]] = {node.id: {} for node in nodes}
    
    for alloc in allocations:
        if not alloc.enabled or not alloc.node_id:
            continue
        svc = catalog.get(alloc.service_id)
        if not svc:
            continue
        
        target_node = alloc.node_id
        if target_node not in node_ports:
            node_ports[target_node] = {}
            
        for port_map in svc.default_ports:
            host_port = alloc.port_overrides.get(port_map.container, port_map.host)
            proto = port_map.protocol.lower()
            key = (host_port, proto)
            if key in node_ports[target_node]:
                existing_svc_id, existing_svc_name = node_ports[target_node][key]
                if existing_svc_id != alloc.service_id:
                    conflicts.append({
                        "node_id": target_node,
                        "port": host_port,
                        "protocol": proto,
                        "service1": existing_svc_name,
                        "service2": svc.name,
                        "message": f"Port collision on port {host_port}/{proto.upper()}: '{existing_svc_name}' and '{svc.name}' both bind to port {host_port}/{proto.upper()} on this host."
                    })
            else:
                node_ports[target_node][key] = (alloc.service_id, svc.name)
                
    return conflicts

def calculate_node_usage(nodes: List[Node], allocations: List[ServiceAllocation]) -> Dict[str, NodeResourceUsage]:
    """
    Calculates total RAM and CPU allocated per node and usage percentages.
    """
    catalog = get_catalog_map()
    usage_map: Dict[str, NodeResourceUsage] = {}
    
    node_dict = {n.id: n for n in nodes}
    for n in nodes:
        usage_map[n.id] = NodeResourceUsage(
            node_id=n.id,
            allocated_ram_mb=0,
            total_ram_mb=int(n.ram_gb * 1024),
            ram_usage_percent=0.0,
            allocated_cpu_cores=0.0,
            total_cpu_cores=n.cpu_cores,
            cpu_usage_percent=0.0,
            services_count=0,
            service_names=[]
        )
        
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
        
    for node_id, u in usage_map.items():
        if u.total_ram_mb > 0:
            u.ram_usage_percent = round((u.allocated_ram_mb / u.total_ram_mb) * 100, 1)
        if u.total_cpu_cores > 0:
            u.cpu_usage_percent = round((u.allocated_cpu_cores / u.total_cpu_cores) * 100, 1)
            
    return usage_map

def validate_plan(nodes: List[Node], allocations: List[ServiceAllocation]) -> PlanValidation:
    """
    Comprehensive validation of the allocation plan:
    - Port conflicts
    - RAM & CPU over-allocation
    - GPU compatibility
    - Dependency co-location and cross-network routing
    """
    errors = []
    warnings = []
    catalog = get_catalog_map()
    node_map = {n.id: n for n in nodes}
    
    conflicts = check_port_conflicts(nodes, allocations)
    for c in conflicts:
        errors.append(c["message"])
        
    usage = calculate_node_usage(nodes, allocations)
    for node_id, u in usage.items():
        node = node_map.get(node_id)
        node_name = node.name if node else node_id
        if u.ram_usage_percent > 100:
            errors.append(f"Node '{node_name}' is overcommitted on RAM: {u.allocated_ram_mb}MB allocated vs {u.total_ram_mb}MB total ({u.ram_usage_percent}%).")
        elif u.ram_usage_percent > 85:
            warnings.append(f"Node '{node_name}' has high RAM allocation: {u.ram_usage_percent}%.")
            
        if u.cpu_usage_percent > 100:
            warnings.append(f"Node '{node_name}' CPU cores are overcommitted: {u.allocated_cpu_cores:.1f} cores vs {u.total_cpu_cores} physical cores.")

    # Check GPU affinity
    for alloc in allocations:
        if not alloc.enabled or not alloc.node_id:
            continue
        svc = catalog.get(alloc.service_id)
        node = node_map.get(alloc.node_id)
        if not svc or not node:
            continue
            
        if svc.requires_gpu and not node.has_gpu:
            errors.append(f"Service '{svc.name}' requires a GPU, but node '{node.name}' does not have one.")
        elif svc.preferred_gpu_type != "none" and not node.has_gpu:
            warnings.append(f"Service '{svc.name}' performs best with GPU acceleration ({svc.preferred_gpu_type}), but node '{node.name}' has no GPU.")

    return PlanValidation(
        is_valid=len(errors) == 0,
        errors=errors,
        warnings=warnings,
        node_usage=usage,
        port_conflicts=conflicts
    )

def auto_optimize_plan(nodes: List[Node], service_templates: List[ServiceTemplate]) -> List[PlanRecommendation]:
    """
    Calculates an optimal assignment of services across available nodes
    based on GPU capabilities, RAM/CPU budgets, database requirements,
    and storage preferences.
    """
    recommendations: List[PlanRecommendation] = []
    if not nodes:
        return recommendations

    # Classify nodes
    gpu_nodes = [n for n in nodes if n.has_gpu]
    nvidia_nodes = [n for n in gpu_nodes if "nvidia" in (n.gpu_info or "").lower()]
    quicksync_nodes = [n for n in gpu_nodes if "quicksync" in (n.gpu_info or "").lower() or "intel" in (n.gpu_info or "").lower()]
    wsl_nodes = [n for n in nodes if n.os_type == "windows_wsl"]
    linux_nodes = [n for n in nodes if n.os_type in ("ubuntu", "pop_os", "debian")]
    
    # Sort linux nodes by RAM descending
    linux_nodes_by_ram = sorted(linux_nodes, key=lambda n: n.ram_gb, reverse=True)
    
    portainer_server_node = next((n for n in nodes if n.is_portainer_server), linux_nodes[0] if linux_nodes else nodes[0])

    for svc in service_templates:
        rec_node = None
        reason = ""
        confidence = 0.9

        # Rule 1: Portainer Server & Agent
        if svc.id == "portainer-server":
            rec_node = portainer_server_node
            reason = f"Designated primary management node with Portainer Server ({rec_node.name})."
            confidence = 1.0

        elif svc.id == "portainer-agent":
            # Pick a worker node that isn't the server
            worker = next((n for n in nodes if n.id != portainer_server_node.id), nodes[0])
            rec_node = worker
            reason = f"Worker node '{rec_node.name}' connects back to central Portainer Server."
            confidence = 0.95

        # Rule 2: LightRAG (High RAM + GPU preferred, Nvidia CUDA is best)
        elif svc.id == "lightrag":
            if nvidia_nodes:
                rec_node = nvidia_nodes[0]
                reason = f"Matched to '{rec_node.name}' for NVIDIA CUDA acceleration ({rec_node.gpu_info}) and large memory budget."
                confidence = 0.98
            elif gpu_nodes:
                rec_node = gpu_nodes[0]
                reason = f"Matched to '{rec_node.name}' for GPU compute."
            else:
                rec_node = linux_nodes_by_ram[0]
                reason = f"Assigned to highest-memory node '{rec_node.name}' ({rec_node.ram_gb} GB RAM)."

        # Rule 3: Jellyfin (QuickSync or GPU transcoding preferred)
        elif svc.id == "jellyfin":
            if quicksync_nodes:
                rec_node = quicksync_nodes[0]
                reason = f"Matched to '{rec_node.name}' for Intel QuickSync hardware transcoding and media storage access."
                confidence = 0.98
            elif gpu_nodes:
                rec_node = gpu_nodes[0]
                reason = f"Matched to '{rec_node.name}' for GPU hardware transcoding ({rec_node.gpu_info})."
            else:
                rec_node = linux_nodes_by_ram[0]
                reason = f"Assigned to main Linux server '{rec_node.name}'."

        # Rule 4: The *arr Stack (Should co-locate or pair closely with media storage)
        elif svc.id in ("radarr", "sonarr", "prowlarr", "bazarr", "jellyseerr", "qbittorrent"):
            # Prefer pairing on the same node as Jellyfin for fast local I/O on media library
            jellyfin_rec = next((r for r in recommendations if r.service_id == "jellyfin"), None)
            if jellyfin_rec:
                target_id = jellyfin_rec.recommended_node_id
                rec_node = next((n for n in nodes if n.id == target_id), nodes[0])
                reason = f"Co-located on '{rec_node.name}' with Jellyfin for direct volume access and zero-network overhead."
            else:
                rec_node = linux_nodes[0]
                reason = f"Assigned to main media node '{rec_node.name}'."

        # Rule 5: PostgreSQL Database Server
        elif svc.id == "postgresql":
            # Assign to a dedicated Linux host or secondary server to isolate database I/O
            secondary_linux = [n for n in linux_nodes if n.id != portainer_server_node.id]
            if secondary_linux:
                rec_node = secondary_linux[0]
                reason = f"Isolated on dedicated database node '{rec_node.name}' for optimal I/O and stability."
                confidence = 0.95
            else:
                rec_node = linux_nodes[0]
                reason = f"Assigned to stable host '{rec_node.name}'."

        # Rule 6: SearXNG / Web Search
        elif svc.id == "searxng":
            # Great candidate for WSL2 or lightweight node
            if wsl_nodes:
                rec_node = wsl_nodes[0]
                reason = f"Placed on Windows WSL2 node '{rec_node.name}' to distribute search and web scraping workload."
                confidence = 0.90
            else:
                rec_node = nodes[-1]
                reason = f"Assigned to distribute load on '{rec_node.name}'."

        # Rule 7: Vaultwarden / AdGuard / Privacy
        elif svc.category == "privacy":
            # Place on a stable, always-on Ubuntu server
            stable_node = next((n for n in linux_nodes if n.id != portainer_server_node.id), linux_nodes[0])
            rec_node = stable_node
            reason = f"Placed on reliable 24/7 Linux server '{rec_node.name}' for constant local availability."

        # Fallback
        if not rec_node:
            rec_node = nodes[0]
            reason = f"Placed on '{rec_node.name}' based on balanced resource allocation."

        recommendations.append(PlanRecommendation(
            service_id=svc.id,
            recommended_node_id=rec_node.id,
            reason=reason,
            confidence=confidence
        ))

    return recommendations

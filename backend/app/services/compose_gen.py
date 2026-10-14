import yaml
from typing import Dict, Any, List, Tuple
from app.models import Node, ServiceAllocation, ServiceTemplate
from app.services.catalog import get_catalog_map

def generate_node_compose(
    node: Node,
    all_nodes: List[Node],
    allocations: List[ServiceAllocation]
) -> Tuple[str, str]:
    """
    Generates a production-ready docker-compose.yml and .env file for the specified node,
    tailored to its OS (Ubuntu, Pop!_OS, Windows WSL) and hardware capabilities.
    """
    catalog = get_catalog_map()
    node_map = {n.id: n for n in all_nodes}
    
    # Find locations of key shared services across the fleet
    postgres_host = "localhost"
    postgres_port = 5432
    jellyfin_host = "localhost"
    jellyfin_port = 8096
    
    for a in allocations:
        if not a.enabled or not a.node_id:
            continue
        target_n = node_map.get(a.node_id)
        if not target_n:
            continue
            
        if a.service_id == "postgresql":
            postgres_host = target_n.hostname
            postgres_port = a.port_overrides.get(5432, 5432)
        elif a.service_id == "jellyfin":
            jellyfin_host = target_n.hostname
            jellyfin_port = a.port_overrides.get(8096, 8096)

    # Filter allocations for this specific node
    node_allocations = [a for a in allocations if a.node_id == node.id and a.enabled]
    
    compose_dict: Dict[str, Any] = {
        "services": {},
        "networks": {
            "homelab-network": {
                "driver": "bridge"
            }
        }
    }
    
    env_lines: List[str] = [
        f"# HomeOrch Environment Configuration for Node: {node.name}",
        f"# Generated for {node.os_type} ({node.hostname})",
        "",
        "PUID=1000",
        "PGID=1000",
        "TZ=Etc/UTC",
        f"NODE_IP={node.hostname}",
        f"REMOTE_POSTGRES_HOST={postgres_host}",
        f"REMOTE_POSTGRES_PORT={postgres_port}",
        f"REMOTE_JELLYFIN_HOST={jellyfin_host}",
        f"REMOTE_JELLYFIN_PORT={jellyfin_port}",
        ""
    ]

    for alloc in node_allocations:
        svc_tpl = catalog.get(alloc.service_id)
        if not svc_tpl:
            continue

        service_def: Dict[str, Any] = {
            "image": svc_tpl.image,
            "container_name": alloc.service_id,
            "restart": "unless-stopped",
            "networks": ["homelab-network"],
        }

        # Ports
        ports = []
        for p in svc_tpl.default_ports:
            host_port = alloc.port_overrides.get(p.container, p.host)
            protocol_suffix = f"/{p.protocol}" if p.protocol != "tcp" else ""
            ports.append(f"{host_port}:{p.container}{protocol_suffix}")
        if ports:
            service_def["ports"] = ports

        # Volumes
        volumes = []
        for v in svc_tpl.storage_requirements:
            custom_host = alloc.volume_overrides.get(v.container_path, v.host_path)
            # Adapt paths if Windows WSL
            if node.os_type == "windows_wsl" and custom_host.startswith("/media/"):
                # WSL typically accesses Windows drives via /mnt/c/ or /mnt/d/
                custom_host = f"/mnt/c/homelab_media/{custom_host.split('/')[-1]}"
            volumes.append(f"{custom_host}:{v.container_path}:{v.mode}")
        if volumes:
            service_def["volumes"] = volumes

        # Environment variables
        env_dict = dict(svc_tpl.env_variables)
        env_dict.update(alloc.env_overrides)
        
        # Cross-node service linking
        if alloc.service_id == "lightrag":
            env_dict["DATABASE_URL"] = f"postgresql://homelab:secure_homelab_password_change_me@{postgres_host}:{postgres_port}/homelab_db"
        elif alloc.service_id == "jellyseerr":
            env_dict["JELLYFIN_HOST"] = f"http://{jellyfin_host}:{jellyfin_port}"

        if env_dict:
            service_def["environment"] = [f"{k}={v}" for k, v in env_dict.items()]

        # Hardware Acceleration / GPU pass-through
        if alloc.service_id == "jellyfin" and node.has_gpu:
            if "intel" in node.gpu_info.lower() or "quicksync" in node.gpu_info.lower() or node.os_type == "ubuntu":
                # QuickSync / VA-API device mapping
                service_def["devices"] = ["/dev/dri:/dev/dri"]
            elif "nvidia" in node.gpu_info.lower():
                service_def["deploy"] = {
                    "resources": {
                        "reservations": {
                            "devices": [
                                {
                                    "driver": "nvidia",
                                    "count": 1,
                                    "capabilities": ["gpu"]
                                }
                            ]
                        }
                    }
                }

        if alloc.service_id == "lightrag" and node.has_gpu and "nvidia" in node.gpu_info.lower():
            service_def["deploy"] = {
                "resources": {
                    "reservations": {
                        "devices": [
                            {
                                "driver": "nvidia",
                                "count": 1,
                                "capabilities": ["gpu"]
                            }
                        ]
                    }
                }
            }

        compose_dict["services"][alloc.service_id] = service_def

    # Format into YAML with header
    header = (
        f"# ====================================================================\n"
        f"# HomeOrch Auto-Generated Docker Stack\n"
        f"# Node: {node.name} ({node.hostname})\n"
        f"# Operating System: {node.os_type}\n"
        f"# GPU: {node.gpu_info if node.has_gpu else 'None'}\n"
        f"# Active Services: {', '.join(compose_dict['services'].keys()) or 'None'}\n"
        f"# ====================================================================\n\n"
    )
    
    yaml_str = header + yaml.dump(compose_dict, sort_keys=False, indent=2)
    env_str = "\n".join(env_lines)

    return yaml_str, env_str

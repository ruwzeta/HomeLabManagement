from typing import Literal, Optional
from pydantic import BaseModel, Field

class PortMapping(BaseModel):
    host: int
    container: int
    protocol: str = "tcp"

class VolumeMapping(BaseModel):
    host_path: str
    container_path: str
    mode: str = "rw"

class NodeBase(BaseModel):
    name: str
    hostname: str
    os_type: Literal["ubuntu", "pop_os", "windows_wsl", "debian", "other"] = "ubuntu"
    cpu_cores: int = 4
    ram_gb: float = 16.0
    disk_gb: float = 500.0
    has_gpu: bool = False
    gpu_info: str = "None"
    ssh_user: str = "root"
    ssh_port: int = 22
    ssh_auth_type: Literal["password", "key"] = "key"
    ssh_key_path: Optional[str] = None
    ssh_password: Optional[str] = None
    deploy_dir: str = "/opt/homelab"
    is_portainer_server: bool = False
    notes: Optional[str] = ""

class NodeCreate(NodeBase):
    pass

class Node(NodeBase):
    id: str
    status: Literal["online", "offline", "untested", "error"] = "untested"
    docker_version: Optional[str] = None
    containers_running: int = 0
    last_checked: Optional[str] = None

class ServiceTemplate(BaseModel):
    id: str
    name: str
    category: Literal["media", "arr", "privacy", "ai", "database", "management", "proxy"]
    description: str
    image: str
    default_ports: list[PortMapping] = []
    min_ram_mb: int = 512
    min_cpu_cores: float = 0.5
    requires_gpu: bool = False
    preferred_gpu_type: Literal["any", "nvidia", "intel_quicksync", "none"] = "none"
    storage_requirements: list[VolumeMapping] = []
    env_variables: dict[str, str] = {}
    dependencies: list[str] = []
    docs_url: Optional[str] = None
    default_enabled: bool = True

class ServiceAllocation(BaseModel):
    service_id: str
    node_id: Optional[str] = None
    enabled: bool = True
    port_overrides: dict[int, int] = {}  # container_port -> host_port
    env_overrides: dict[str, str] = {}
    volume_overrides: dict[str, str] = {}  # container_path -> host_path

class PlanRecommendation(BaseModel):
    service_id: str
    recommended_node_id: str
    reason: str
    confidence: float

class NodeResourceUsage(BaseModel):
    node_id: str
    allocated_ram_mb: int
    total_ram_mb: int
    ram_usage_percent: float
    allocated_cpu_cores: float
    total_cpu_cores: int
    cpu_usage_percent: float
    services_count: int
    service_names: list[str]

class PlanValidation(BaseModel):
    is_valid: bool
    errors: list[str]
    warnings: list[str]
    node_usage: dict[str, NodeResourceUsage]
    port_conflicts: list[dict]

class DeployRequest(BaseModel):
    node_id: str
    restart: bool = False
    pull_latest: bool = True

class SSHTestResult(BaseModel):
    success: bool
    message: str
    docker_installed: bool = False
    docker_compose_installed: bool = False
    docker_version: Optional[str] = None
    os_release: Optional[str] = None
    system_load: Optional[str] = None

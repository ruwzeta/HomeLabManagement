import re
from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator

OsType = Literal["ubuntu", "pop_os", "windows_wsl", "debian", "fedora", "arch", "other"]
GpuVendor = Literal["none", "nvidia", "intel", "amd"]
LLMApiKind = Literal["ollama", "openai", "llamacpp"]
ServiceCategory = Literal[
    "media", "arr", "privacy", "ai", "llm", "ml", "database",
    "management", "proxy", "monitoring", "home", "custom",
]


class PortMapping(BaseModel):
    host: int
    container: int
    protocol: str = "tcp"


class VolumeMapping(BaseModel):
    host_path: str
    container_path: str
    mode: str = "rw"


# ---------------------------------------------------------------------------
# Nodes
# ---------------------------------------------------------------------------

class NodeBase(BaseModel):
    name: str
    hostname: str
    os_type: OsType = "ubuntu"
    # "local" runs docker commands on the machine hosting HomeOrch (no SSH).
    connection_type: Literal["ssh", "local"] = "ssh"
    cpu_cores: int = 4
    ram_gb: float = 16.0
    disk_gb: float = 500.0
    has_gpu: bool = False
    gpu_info: str = "None"
    gpu_vendor: GpuVendor = "none"
    gpu_count: int = 0
    gpu_vram_gb: float = 0.0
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


class NodePublic(Node):
    """Node as returned by the API: the SSH password is never sent back."""
    has_ssh_password: bool = False

    @classmethod
    def from_node(cls, node: Node) -> "NodePublic":
        data = node.model_dump()
        data["has_ssh_password"] = bool(node.ssh_password)
        data["ssh_password"] = None
        return cls(**data)


# ---------------------------------------------------------------------------
# Service catalog & allocations
# ---------------------------------------------------------------------------

class ServiceTemplate(BaseModel):
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,62}$")
    name: str
    category: ServiceCategory
    description: str = ""
    image: str
    default_ports: list[PortMapping] = []
    min_ram_mb: int = 512
    min_cpu_cores: float = 0.5
    requires_gpu: bool = False
    preferred_gpu_type: Literal["any", "nvidia", "intel_quicksync", "amd", "none"] = "none"
    # GPUs to reserve when the service runs on a GPU node (-1 = all).
    gpu_count: int = 1
    min_vram_mb: int = 0
    storage_requirements: list[VolumeMapping] = []
    # Values may reference other services, e.g. "{{service:ollama:url}}",
    # or generated secrets, e.g. "{{secret:postgres_password}}".
    env_variables: dict[str, str] = {}
    command: Optional[list[str]] = None
    shm_size: Optional[str] = None
    ipc: Optional[str] = None
    cap_add: list[str] = []
    devices: list[str] = []
    # Route all traffic through another service's network (e.g. a VPN gateway) when
    # both are on the same node: compose `network_mode: service:<id>`.
    network_via: Optional[str] = None
    dependencies: list[str] = []
    docs_url: Optional[str] = None
    default_enabled: bool = True
    # Services that should live on an always-on host (not a desktop / WSL box).
    always_on: bool = False
    # Marks services exposing an LLM API the "AI Lab" can manage.
    api_kind: Optional[LLMApiKind] = None
    # Image used instead of `image` when the node's GPU of that vendor is passed through.
    gpu_images: dict[GpuVendor, str] = {}
    builtin: bool = True


class ServiceAllocation(BaseModel):
    service_id: str
    node_id: Optional[str] = None
    enabled: bool = True
    port_overrides: dict[int, int] = {}  # container_port -> host_port
    env_overrides: dict[str, str] = {}
    volume_overrides: dict[str, str] = {}  # container_path -> host_path


# ---------------------------------------------------------------------------
# Planner
# ---------------------------------------------------------------------------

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


# ---------------------------------------------------------------------------
# Deployment / runtime
# ---------------------------------------------------------------------------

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


class DiscoveredFacts(BaseModel):
    os_release: Optional[str] = None
    cpu_cores: Optional[int] = None
    ram_gb: Optional[float] = None
    disk_gb: Optional[float] = None
    gpu_vendor: GpuVendor = "none"
    gpu_count: int = 0
    gpu_info: str = "None"
    gpu_vram_gb: float = 0.0
    docker_version: Optional[str] = None
    compose_version: Optional[str] = None


class ContainerInfo(BaseModel):
    id: str
    name: str
    image: str
    state: str
    status: str
    ports: str = ""
    created: str = ""
    compose_project: Optional[str] = None
    compose_service: Optional[str] = None
    job_id: Optional[str] = None


class ContainerStats(BaseModel):
    id: str
    name: str
    cpu_percent: Optional[float] = None
    mem_usage: str = ""
    mem_percent: Optional[float] = None
    net_io: str = ""
    block_io: str = ""
    pids: Optional[int] = None


class GpuMetrics(BaseModel):
    index: int
    name: str
    utilization_percent: Optional[float] = None
    memory_used_mb: Optional[float] = None
    memory_total_mb: Optional[float] = None
    temperature_c: Optional[float] = None
    power_w: Optional[float] = None


class HostMetrics(BaseModel):
    node_id: str
    reachable: bool
    error: Optional[str] = None
    load_1: Optional[float] = None
    load_5: Optional[float] = None
    load_15: Optional[float] = None
    cpu_cores: Optional[int] = None
    mem_total_mb: Optional[float] = None
    mem_used_mb: Optional[float] = None
    disk_total_gb: Optional[float] = None
    disk_used_gb: Optional[float] = None
    uptime_seconds: Optional[float] = None
    containers_running: Optional[int] = None
    gpus: list[GpuMetrics] = []


class DeploymentLog(BaseModel):
    id: str
    node_id: str
    created_at: str
    status: str
    action: str = "up"
    log_output: str


# ---------------------------------------------------------------------------
# Jobs (one-off containers: model training, fine-tuning, batch inference...)
# ---------------------------------------------------------------------------

JobStatus = Literal["pending", "running", "succeeded", "failed", "cancelled", "unknown"]


class JobCreate(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    node_id: str
    image: str = Field(min_length=1)
    command: list[str] = []
    env: dict[str, str] = {}
    volumes: list[VolumeMapping] = []
    # "all", a count ("1", "2") or explicit devices ("device=0,1"). None = no GPU.
    gpus: Optional[str] = Field(default=None, pattern=r"^(all|\d+|device=\d+(,\d+)*)$")
    shm_size: Optional[str] = Field(default=None, pattern=r"^\d+[bkmg]?$")
    ipc_host: bool = False
    workdir: Optional[str] = None


class Job(JobCreate):
    id: str
    status: JobStatus = "pending"
    container_name: str
    created_at: str
    started_at: Optional[str] = None
    finished_at: Optional[str] = None
    exit_code: Optional[int] = None
    error: Optional[str] = None


# ---------------------------------------------------------------------------
# LLM endpoints
# ---------------------------------------------------------------------------

class LLMEndpoint(BaseModel):
    service_id: str
    service_name: str
    api_kind: LLMApiKind
    node_id: Optional[str] = None  # None for registered external endpoints
    node_name: str
    base_url: str
    external: bool = False


class ExternalLLMEndpointCreate(BaseModel):
    """An LLM server HomeOrch did not deploy, e.g. a native llama-server.exe."""
    name: str = Field(min_length=1, max_length=80)
    base_url: str = Field(pattern=r"^https?://[A-Za-z0-9.\-\[\]:]+/?$")
    api_kind: LLMApiKind = "llamacpp"


class LLMModel(BaseModel):
    name: str
    size_bytes: Optional[int] = None
    modified_at: Optional[str] = None
    family: Optional[str] = None
    parameter_size: Optional[str] = None
    quantization: Optional[str] = None
    # llama.cpp router only: unloaded / loading / loaded / sleeping / downloading / incomplete
    status: Optional[str] = None


class ModelPullRequest(BaseModel):
    name: str = Field(min_length=1, max_length=200)


# ---------------------------------------------------------------------------
# Home Assistant (HAOS VM on a node)
# ---------------------------------------------------------------------------

class HomeAssistantConfig(BaseModel):
    node_id: Optional[str] = None
    vm_name: str = Field(default="haos", pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
    url: str = Field(default="", pattern=r"^(https?://[^\s/?#]+/?)?$", description="e.g. http://10.0.0.178")
    # Long-lived access token (HA profile -> Security). Write-only: never returned by the API.
    token: Optional[str] = None


class HomeAssistantConfigPublic(HomeAssistantConfig):
    has_token: bool = False

    @classmethod
    def from_config(cls, cfg: HomeAssistantConfig) -> "HomeAssistantConfigPublic":
        return cls(**{**cfg.model_dump(), "token": None}, has_token=bool(cfg.token))


# ---------------------------------------------------------------------------
# OS package updates
# ---------------------------------------------------------------------------

PackageManager = Literal["apt", "dnf", "pacman"]
Weekday = Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
PACKAGE_NAME_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9.+_:@-]{0,127}$"


class UpdatePolicy(BaseModel):
    # manual: only from the UI. check: nightly check. install: check, and install in the window.
    mode: Literal["manual", "check", "install"] = "manual"
    window_days: list[Weekday] = ["sun"]
    window_start: str = Field(default="03:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    auto_reboot: Literal["never", "if_required"] = "never"
    held_packages: list[str] = []

    @field_validator("held_packages")
    @classmethod
    def _valid_names(cls, names: list[str]) -> list[str]:
        for name in names:
            if not re.match(PACKAGE_NAME_PATTERN, name):
                raise ValueError(f"Not a package name: {name!r}")
        return sorted(set(names))


class PackageUpdate(BaseModel):
    name: str
    current_version: Optional[str] = None
    new_version: Optional[str] = None
    repo: Optional[str] = None
    security: bool = False


class NodeUpdateState(BaseModel):
    node_id: str
    policy: UpdatePolicy = UpdatePolicy()
    pkg_manager: Optional[PackageManager] = None
    os_release: Optional[str] = None
    kernel: Optional[str] = None
    # The root helper is installed and this node's SSH user may run it (root, or sudo without a password).
    helper_ready: bool = False
    helper_version: Optional[int] = None
    updates_pending: int = 0
    security_pending: int = 0
    reboot_required: bool = False
    packages: list[PackageUpdate] = []
    last_check: Optional[str] = None
    last_check_error: Optional[str] = None
    last_apply: Optional[str] = None
    last_scheduled_apply: Optional[str] = None
    security_since: Optional[str] = None
    security_notified_at: Optional[str] = None


class UpdateRun(BaseModel):
    id: str
    node_id: str
    kind: Literal["check", "apply", "reboot", "prepare"]
    trigger: Literal["manual", "schedule"] = "manual"
    started_at: str
    finished_at: Optional[str] = None
    status: Literal["success", "error"] = "error"
    summary: str = ""
    packages: list[PackageUpdate] = []
    log: str = ""


class NodeUpdateOverview(BaseModel):
    node_id: str
    node_name: str
    hostname: str
    os_type: OsType
    # Windows (WSL) and the HomeOrch host itself are listed but not managed.
    eligible: bool
    reason: Optional[str] = None
    busy: bool = False
    state: NodeUpdateState


class PrepareUpdatesRequest(BaseModel):
    # Used once for the SSH session that installs the helper; never stored.
    sudo_password: Optional[str] = None

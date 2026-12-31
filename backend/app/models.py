import ipaddress
import re
from datetime import date
from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator

OsType = Literal["ubuntu", "pop_os", "windows_wsl", "windows", "debian", "fedora", "arch", "other"]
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


class ServiceBuild(BaseModel):
    """Build the image on the node instead of pulling it (compose `build:`)."""
    # Build context: a git URL ("https://github.com/o/r.git#<commit>") or a path on the node.
    context: str
    # Dockerfile text, so no file has to exist in the context.
    dockerfile_inline: str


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

# ---------------------------------------------------------------------------
# Service connectors: what HomeOrch knows how to check, read and do for a service
# ---------------------------------------------------------------------------

_API_PATH = r"^/[^\s#]*$"
_WIDGET_FIELD = r"^[A-Za-z0-9_.\-]*#?$"


class HealthCheck(BaseModel):
    """How HomeOrch decides a service is up. ``http`` asks ``path`` on a container port (a reply
    below 500 counts, or one of ``ok_status``); ``tcp`` only opens the port; ``container`` only
    looks at whether the container runs."""
    kind: Literal["http", "tcp", "container"] = "http"
    port: Optional[int] = Field(default=None, ge=1, le=65535)  # container port; default: the first one
    path: str = Field(default="/", pattern=_API_PATH)
    ok_status: list[int] = []
    # Send the service's credential with the check (for APIs that answer 401 to everything else).
    with_credential: bool = False


class CredentialSpec(BaseModel):
    """Where a service's API key comes from and how it is sent.

    - ``config_file``: read from a file the service writes itself (``file`` is its path inside the
      container, found on the node through the service's volumes); ``pattern``'s first group is the key.
    - ``paste``: typed once in HomeOrch and stored as a secret.
    - ``media``: the key already saved in the Media tab (``file`` names it: jellyfin or jellyseerr).
    - ``home_assistant``: the access token saved in the Home Assistant tab.
    """
    kind: Literal["none", "config_file", "paste", "media", "home_assistant"] = "none"
    file: str = Field(default="", max_length=300)
    pattern: str = Field(default="", max_length=200)
    # Header name, or "basic" (the key is user:password), or "query:<name>" (sent as a URL parameter).
    send_as: str = Field(default="X-Api-Key", pattern=r"^(basic|query:[A-Za-z0-9_]{1,40}|[A-Za-z0-9-]{1,60})$")
    # How the value is written into the header; {key} is replaced, e.g. 'MediaBrowser Token="{key}"'.
    template: str = Field(default="{key}", max_length=100)
    help: str = Field(default="", max_length=300)  # where to find it, for pasted keys

    @field_validator("pattern")
    @classmethod
    def _regex(cls, v: str) -> str:
        if v:
            try:
                if re.compile(v).groups < 1:
                    raise ValueError("The pattern needs a group around the key")
            except re.error as exc:
                raise ValueError(f"Not a regular expression: {exc}") from exc
        return v


class WidgetStat(BaseModel):
    """One number on a service's card, read from a JSON API.

    ``field`` is a dotted path into the reply (``Items.0.Name``); a trailing ``#`` counts a list.
    ``where`` counts only the list items whose fields match (a value ending in ``*`` matches by prefix).
    """
    label: str = Field(min_length=1, max_length=40)
    path: str = Field(pattern=_API_PATH, max_length=300)
    field: str = Field(default="", pattern=_WIDGET_FIELD, max_length=120)
    where: dict[str, str] = {}
    format: Literal["number", "count", "percent", "bytes"] = "number"


class ConnectorAction(BaseModel):
    """A button on a service's card that calls the service's own API."""
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,40}$")
    label: str = Field(min_length=1, max_length=40)
    method: Literal["POST", "PUT", "GET", "DELETE"] = "POST"
    path: str = Field(pattern=_API_PATH, max_length=300)
    body: Optional[dict] = None
    confirm: bool = False  # ask before running it


class BackupHint(BaseModel):
    """What to back up: container paths, mapped to folders on the node through the service's volumes.
    None means every read-write bind mount; an empty list means nothing worth keeping (caches, models)."""
    paths: Optional[list[str]] = None
    stop: bool = False  # stop the container while it is copied (databases)


class ServiceConnector(BaseModel):
    health: HealthCheck = HealthCheck()
    credential: CredentialSpec = CredentialSpec()
    widgets: list[WidgetStat] = Field(default=[], max_length=6)
    actions: list[ConnectorAction] = Field(default=[], max_length=8)
    backup: BackupHint = BackupHint()
    # The web UI: a container port (default: the health port) and path.
    web_port: Optional[int] = Field(default=None, ge=1, le=65535)
    web_path: str = Field(default="/", pattern=_API_PATH)
    has_web: bool = True
    # Whether the service asks for a login before it does anything (as it ships, before you change it),
    # and how bad it is when someone on the network reaches it without one. Read by the exposure audit.
    login: Literal["yes", "optional", "no", "unknown"] = "unknown"
    open_risk: Literal["low", "medium", "high"] = "medium"


class ServiceTemplate(BaseModel):
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,62}$")
    name: str
    category: ServiceCategory
    description: str = ""
    image: str
    # When set, `image` is the tag the node builds from this instead of pulling.
    build: Optional[ServiceBuild] = None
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
    init: bool = False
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
    # How HomeOrch checks it, reads its numbers and calls its API (Service Hub).
    connector: Optional[ServiceConnector] = None
    builtin: bool = True

    @field_validator("docs_url")
    @classmethod
    def _web_link_only(cls, v: Optional[str]) -> Optional[str]:
        # Shown as a link in the UI, so no javascript: or data: URLs.
        return v if v and re.match(r"^https?://", v, re.IGNORECASE) else None


# ---------------------------------------------------------------------------
# Service packs: several catalog services installed together on one node
# ---------------------------------------------------------------------------

# A folder on the node for a bind mount: absolute, or relative to the node's stack folder.
# No ":" (the compose volume separator), no "..", nothing that isn't a plain path character.
HOST_PATH_PATTERN = r"^(/|\./)[A-Za-z0-9._/ -]{0,250}$"


class PackInput(BaseModel):
    """A question the install form asks, written into one member's volume or environment."""
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,40}$")
    label: str
    help: str = ""
    kind: Literal["path", "text"] = "path"
    default: str = ""
    service_id: str
    # kind "path": the container path whose host folder this sets; kind "text": an env variable.
    container_path: str = ""
    env: str = ""


class PackMember(BaseModel):
    service_id: str
    role: str = ""  # what it does in the pack, shown on the card
    optional: bool = False
    # Env overrides for the pack's main service when this optional member is left out.
    skip_env: dict[str, str] = {}


class ServicePack(BaseModel):
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,62}$")
    name: str
    tagline: str = ""
    description: str = ""
    # The member people open; its connector and web UI stand for the pack.
    main: str
    members: list[PackMember]
    inputs: list[PackInput] = []
    # Steps to do in the app after the first deploy, shown once the pack is installed.
    next_steps: list[str] = []
    docs_url: Optional[str] = None
    # What runs better with a GPU, said on the card ("Face and object search").
    gpu_note: str = ""


class PackMemberStatus(BaseModel):
    service_id: str
    name: str
    role: str = ""
    optional: bool = False
    enabled: bool = False
    node_id: Optional[str] = None


class PackView(ServicePack):
    state: Literal["available", "partial", "installed", "split"] = "available"
    node_id: Optional[str] = None
    member_status: list[PackMemberStatus] = []
    # The install form's current answers, from the members' overrides (defaults where unset).
    values: dict[str, str] = {}


class PackInstallRequest(BaseModel):
    node_id: str
    inputs: dict[str, str] = {}
    # Optional members to leave out; required members are always installed.
    skip: list[str] = []


class PackInstallResult(BaseModel):
    pack: PackView
    allocations: list["ServiceAllocation"]
    warnings: list[str] = []


class ServiceAllocation(BaseModel):
    service_id: str
    node_id: Optional[str] = None
    enabled: bool = True
    port_overrides: dict[int, int] = {}  # container_port -> host_port
    env_overrides: dict[str, str] = {}
    volume_overrides: dict[str, str] = {}  # container_path -> host_path
    # False for a container HomeOrch adopted but didn't start: it is checked and shown, never
    # deployed, and HomeOrch reaches it by node address and published port.
    managed: bool = True
    container_name: Optional[str] = Field(default=None, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")


# ---------------------------------------------------------------------------
# Planner
# ---------------------------------------------------------------------------

class PlacementFactor(BaseModel):
    """One thing the planner weighed for a node: good for it, bad for it, or just context."""
    text: str
    effect: Literal["good", "bad", "info"] = "info"


class PlacementAlternative(BaseModel):
    node_id: str
    node_name: str
    score: float
    # The main reason it lost (or "" when it was nearly as good).
    summary: str = ""


class PlanRecommendation(BaseModel):
    service_id: str
    recommended_node_id: str
    reason: str
    confidence: float
    # keep: already running there, so leave it. place: not running anywhere yet.
    action: Literal["keep", "place"] = "place"
    # Node the plan had it on before (None when unassigned).
    current_node_id: Optional[str] = None
    factors: list[PlacementFactor] = []
    alternatives: list[PlacementAlternative] = []
    warnings: list[str] = []


class NodePlacementSummary(BaseModel):
    """What the planner knew about a node when it placed services."""
    node_id: str
    node_name: str
    reachable: Optional[bool] = None
    # "metrics" = Insights history, "live" = only a container list, "spec" = node specs only.
    source: Literal["metrics", "live", "spec"] = "spec"
    mem_used_mb: Optional[float] = None
    mem_total_mb: Optional[float] = None
    cpu_avg_percent: Optional[float] = None
    cpu_peak_percent: Optional[float] = None
    disk_free_gb: Optional[float] = None
    uptime_percent: Optional[float] = None
    containers: list[str] = []
    # Catalog services found running here that the plan does not have on this node.
    unplanned_services: list[str] = []
    ports_in_use: list[int] = []


class AutoOptimizeResult(BaseModel):
    recommendations: list[PlanRecommendation]
    nodes: list[NodePlacementSummary] = []
    notes: list[str] = []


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
    gpu_error: Optional[str] = None  # why an NVIDIA node has no GPU readings
    # Raw counters since boot; Insights turns two samples into CPU % and network rates.
    cpu_ticks_total: Optional[int] = None
    cpu_ticks_idle: Optional[int] = None
    net_rx_bytes: Optional[int] = None
    net_tx_bytes: Optional[int] = None


class GpuContainer(BaseModel):
    """A running container that was given an NVIDIA GPU."""
    name: str
    image: str = ""
    job_id: Optional[str] = None
    service: Optional[str] = None  # compose service name


class GamingJob(BaseModel):
    id: str
    name: str
    training: bool = False
    epoch: Optional[int] = None
    epochs: Optional[int] = None


GamingPhase = Literal["off", "freeing", "ready", "attention"]


class GamingState(BaseModel):
    """Gaming mode on one node: GPU work is stopped and new GPU jobs are refused until it ends."""
    node_id: str
    phase: GamingPhase = "off"
    started_at: Optional[str] = None
    stopped_jobs: list[GamingJob] = []
    # Restarted when Gaming mode ends.
    stopped_containers: list[str] = []
    unloaded_models: list[str] = []
    # The GPU's memory once everything was stopped, when it could be read.
    free_mb: Optional[float] = None
    total_mb: Optional[float] = None
    # What still holds the GPU, or what didn't come back when Gaming mode ended.
    problems: list[str] = []

    @property
    def active(self) -> bool:
        return self.phase != "off"


class LoadedModel(BaseModel):
    service_id: str
    service_name: str
    name: str
    vram_mb: Optional[float] = None
    can_unload: bool = True


class GpuNode(BaseModel):
    node_id: str
    node_name: str
    reachable: bool
    error: Optional[str] = None
    gpus: list[GpuMetrics] = []
    gpu_error: Optional[str] = None
    jobs: list[GamingJob] = []
    containers: list[GpuContainer] = []  # GPU containers that aren't jobs
    models: list[LoadedModel] = []
    gaming: GamingState


class GamingNode(BaseModel):
    node_id: str
    node_name: str
    gaming: GamingState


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

JobStatus = Literal["queued", "pending", "running", "succeeded", "failed", "cancelled", "unknown"]
# When a job on an NVIDIA GPU may start: as soon as the card has room, or during the overnight hours.
QueueWhen = Literal["now", "overnight"]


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
    when: QueueWhen = "now"  # NVIDIA GPU jobs only; others start at once


class QueueEntry(BaseModel):
    """A job's place in its node's GPU queue. Kept while it runs, so it can be put back."""
    queued_at: str
    training: bool = False  # goes first, and can be paused and continued
    vram_gb: Optional[float] = None  # estimated need; None when it can't be known
    front: bool = False  # it was running already
    cards: Optional[int] = None  # how many of the visible cards it uses, from the first; None for all
    problem: Optional[str] = None  # why it couldn't start the last time it was tried


class Job(JobCreate):
    id: str
    status: JobStatus = "pending"
    container_name: str
    created_at: str
    started_at: Optional[str] = None
    finished_at: Optional[str] = None
    exit_code: Optional[int] = None
    error: Optional[str] = None
    queue: Optional[QueueEntry] = None  # None for jobs that don't go through the GPU queue


class QueueSettings(BaseModel):
    """The overnight hours (local time, TZ) and the services that may be stopped to make room for a job."""
    start: str = Field(default="23:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    end: str = Field(default="07:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    low_priority: dict[str, list[str]] = {}  # node id -> container names


class QueueItem(BaseModel):
    id: str
    name: str
    node_id: str
    node_name: str
    training: bool
    ml: bool  # an ML Studio run rather than an AI Lab job
    when: QueueWhen
    status: JobStatus
    epoch: Optional[int] = None
    epochs: Optional[int] = None
    vram_gb: Optional[float] = None
    note: str = ""  # what it is waiting for, or when it pauses


class QueueView(BaseModel):
    settings: QueueSettings
    overnight: bool  # whether it is overnight now
    clock: str  # HomeOrch's local time, which the hours refer to
    jobs: list[QueueItem]
    stopped_services: dict[str, list[str]]  # node id -> services stopped for a job, started again afterwards


class QueueChange(BaseModel):
    when: QueueWhen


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

Weekday = Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


class HomeAssistantBackupSchedule(BaseModel):
    enabled: bool = False
    days: list[Weekday] = ["sun"]
    time: str = Field(default="03:30", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    # 0 = keep all; >0 = delete older backups automatically after creating one.
    keep_last: int = Field(default=5, ge=0, le=100)
    last_scheduled_at: Optional[str] = None

    @field_validator("days")
    @classmethod
    def _unique_days(cls, days: list[Weekday]) -> list[Weekday]:
        order = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
        return [d for d in order if d in set(days)]


class HomeAssistantBackup(BaseModel):
    slug: str
    name: str
    date: str = ""
    type: str = "full"
    size_mb: float = 0.0
    compressed: bool = True
    protected: bool = False


class HomeAssistantBackupCreate(BaseModel):
    name: str = Field(default="", max_length=120)


class HomeAssistantPruneRequest(BaseModel):
    keep_last: int = Field(default=5, ge=1, le=100)


class HomeAssistantAutomationPreset(BaseModel):
    id: str
    alias: str
    description: str
    category: str
    installed: bool = False
    entity_id: Optional[str] = None
    state: Optional[str] = None


class HomeAssistantConfig(BaseModel):
    node_id: Optional[str] = None
    vm_name: str = Field(default="haos", pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
    url: str = Field(default="", pattern=r"^(https?://[^\s/?#]+/?)?$", description="e.g. http://10.0.0.178")
    # Long-lived access token (HA profile -> Security). Write-only: never returned by the API.
    token: Optional[str] = None
    backup_schedule: HomeAssistantBackupSchedule = HomeAssistantBackupSchedule()


class HomeAssistantConfigPublic(HomeAssistantConfig):
    has_token: bool = False

    @classmethod
    def from_config(cls, cfg: HomeAssistantConfig) -> "HomeAssistantConfigPublic":
        return cls(**{**cfg.model_dump(), "token": None}, has_token=bool(cfg.token))


# ---------------------------------------------------------------------------
# Media (Jellyfin + Jellyseerr)
# ---------------------------------------------------------------------------

class MediaConfig(BaseModel):
    # Empty URL: derived from the node and port the planner gave the service.
    jellyfin_url: str = Field(default="", pattern=r"^(https?://[^\s/?#]+/?)?$")
    jellyseerr_url: str = Field(default="", pattern=r"^(https?://[^\s/?#]+/?)?$")
    # Write-only: never returned by the API.
    jellyfin_api_key: Optional[str] = None
    jellyseerr_api_key: Optional[str] = None


class MediaConfigPublic(MediaConfig):
    has_jellyfin_api_key: bool = False
    has_jellyseerr_api_key: bool = False

    @classmethod
    def from_config(cls, cfg: MediaConfig) -> "MediaConfigPublic":
        return cls(**{**cfg.model_dump(), "jellyfin_api_key": None, "jellyseerr_api_key": None},
                   has_jellyfin_api_key=bool(cfg.jellyfin_api_key), has_jellyseerr_api_key=bool(cfg.jellyseerr_api_key))


class MediaUserCreate(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    password: str = Field(default="", max_length=256)


class MediaWireRequest(BaseModel):
    # Jellyfin admin login, only needed while Jellyseerr has not been set up. Never stored.
    username: str = Field(default="", max_length=128)
    password: str = Field(default="", max_length=256)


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


# ---------------------------------------------------------------------------
# ML Studio: datasets, model plans and runs (train / val / test / predict / export)
# ---------------------------------------------------------------------------

MLFramework = Literal["ultralytics", "pytorch"]
# Ultralytics tasks, plus classify / regress for custom PyTorch networks.
MLTask = Literal["detect", "segment", "classify", "pose", "obb", "regress"]
DatasetFormat = Literal["yolo", "imagefolder", "csv"]
MLRunKind = Literal["train", "val", "test", "predict", "export"]
LayerType = Literal[
    "linear", "conv2d", "maxpool2d", "avgpool2d", "adaptiveavgpool2d", "flatten", "relu", "leakyrelu",
    "gelu", "silu", "sigmoid", "tanh", "softmax", "dropout", "batchnorm1d", "batchnorm2d",
]
# Absolute path on the node, or ./relative to its deploy dir. ':' would break `docker run -v`.
NODE_PATH_PATTERN = r"^(/|\./)[^:\x00\n]*$"
ULTRALYTICS_TASKS = ("detect", "segment", "classify", "pose", "obb")
PYTORCH_TASKS = ("classify", "regress")


class MLDatasetCreate(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    node_id: str
    path: str = Field(pattern=NODE_PATH_PATTERN, description="Dataset folder (or .csv file) on the node")
    format: DatasetFormat = "yolo"
    # YOLO only: data.yaml, relative to the dataset folder.
    data_yaml: str = Field(default="data.yaml", pattern=r"^[^/:\x00\n][^:\x00\n]*$")
    # CSV only: the column to predict.
    target_column: Optional[str] = None
    description: str = ""


class DatasetInspection(BaseModel):
    ok: bool
    message: str = ""
    checked_at: str
    classes: list[str] = []
    splits: dict[str, int] = {}  # images (or rows) per split
    total: int = 0
    columns: list[str] = []  # CSV header


class MLDataset(MLDatasetCreate):
    id: str
    created_at: str
    inspection: Optional[DatasetInspection] = None


class LayerSpec(BaseModel):
    type: LayerType
    out_features: Optional[int] = Field(default=None, ge=1, le=1_000_000)  # linear
    out_channels: Optional[int] = Field(default=None, ge=1, le=65536)  # conv2d
    kernel_size: int = Field(default=3, ge=1, le=31)
    stride: int = Field(default=1, ge=1, le=16)
    padding: int = Field(default=0, ge=0, le=32)
    output_size: int = Field(default=1, ge=1, le=512)  # adaptiveavgpool2d
    p: float = Field(default=0.5, ge=0, lt=1)  # dropout


class TrainParams(BaseModel):
    epochs: int = Field(default=50, ge=1, le=10000)
    imgsz: int = Field(default=640, ge=32, le=4096)
    batch: int = Field(default=16, ge=-1, le=4096)  # -1: Ultralytics auto-batch
    lr0: float = Field(default=0.01, gt=0, le=10)
    optimizer: Literal["auto", "SGD", "Adam", "AdamW"] = "auto"
    patience: int = Field(default=50, ge=0, le=10000)
    workers: int = Field(default=4, ge=0, le=64)
    seed: int = 0
    cos_lr: bool = False
    amp: bool = True
    # Custom PyTorch: share of the data held out when the dataset has no val / test split.
    val_fraction: float = Field(default=0.2, ge=0, lt=1)
    test_fraction: float = Field(default=0.0, ge=0, lt=1)
    # Any other Ultralytics train argument, e.g. {"mosaic": 0.5, "fliplr": 0.0, "cache": true}.
    extra: dict[str, str | int | float | bool] = {}

    @field_validator("extra")
    @classmethod
    def _valid_keys(cls, extra: dict) -> dict:
        for key in extra:
            if not re.match(r"^[a-z_][a-z0-9_]*$", key):
                raise ValueError(f"Not a training argument name: {key!r}")
        return extra


class MLPlanCreate(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    description: str = ""
    framework: MLFramework = "ultralytics"
    task: MLTask = "detect"
    # Ultralytics: weights (yolo26n.pt) to fine-tune, or a model yaml (yolo26n.yaml) to train from scratch.
    base_model: str = Field(default="yolo26n.pt", pattern=r"^[A-Za-z0-9][A-Za-z0-9_.\-]*\.(pt|yaml|yml)$")
    # Custom PyTorch: a sequential network and its input shape, e.g. [3, 64, 64] or [12] for 12 CSV features.
    layers: list[LayerSpec] = []
    input_shape: list[int] = []
    dataset_id: Optional[str] = None
    params: TrainParams = TrainParams()


class MLPlan(MLPlanCreate):
    id: str
    created_at: str
    updated_at: str


class LayerShape(BaseModel):
    index: int
    type: str
    output_shape: list[int]
    params: int


class NodeFit(BaseModel):
    node_id: str
    node_name: str
    device: Literal["cuda", "cpu"]
    gpu: str = ""
    vram_gb: float = 0
    fits: bool
    score: float
    reason: str


class MLPlanCheck(BaseModel):
    ok: bool
    errors: list[str] = []
    warnings: list[str] = []
    params: Optional[int] = None
    gflops: Optional[float] = None
    est_train_vram_gb: Optional[float] = None
    est_infer_vram_gb: Optional[float] = None
    layers: list[LayerShape] = []
    node_fits: list[NodeFit] = []
    recommended_node_id: Optional[str] = None


class SahiParams(BaseModel):
    enabled: bool = False
    slice_height: int = Field(default=640, ge=64, le=8192)
    slice_width: int = Field(default=640, ge=64, le=8192)
    overlap_height_ratio: float = Field(default=0.2, ge=0, lt=1)
    overlap_width_ratio: float = Field(default=0.2, ge=0, lt=1)
    # Also run the model on the whole image and merge, so large objects are not lost.
    perform_standard_pred: bool = True
    postprocess_type: Literal["GREEDYNMM", "NMM", "NMS"] = "GREEDYNMM"
    postprocess_match_metric: Literal["IOS", "IOU"] = "IOS"
    postprocess_match_threshold: float = Field(default=0.5, gt=0, le=1)


class MLRunCreate(BaseModel):
    plan_id: str
    kind: MLRunKind
    node_id: Optional[str] = None  # default: the dataset's node, else the plan check's recommendation
    dataset_id: Optional[str] = None  # default: the plan's dataset
    # None: the plan's base model; "run:<id>": best.pt of an earlier train run; or a .pt path on the node.
    weights: Optional[str] = Field(default=None, pattern=r"^(run:[a-f0-9]{6,32}|(/|\./)[^:\x00\n]*)$")
    # predict: image, folder or video on the node (or a .csv file for tabular networks)
    source: Optional[str] = Field(default=None, pattern=NODE_PATH_PATTERN)
    device: str = Field(default="auto", pattern=r"^(auto|cpu|all|\d+(,\d+)*)$")  # GPU indices on the node
    imgsz: Optional[int] = Field(default=None, ge=32, le=8192)
    conf: float = Field(default=0.25, ge=0, le=1)
    iou: float = Field(default=0.7, gt=0, le=1)
    sahi: SahiParams = SahiParams()
    export_format: Literal["onnx", "torchscript", "openvino", "engine", "tflite", "coreml", "ncnn"] = "onnx"
    image: Optional[str] = None  # override the container image
    # Overrides of the plan's training parameters for this run only (epochs, batch...).
    params: dict[str, str | int | float | bool] = {}
    # On an NVIDIA GPU: when it may start. Training waits for the night unless told otherwise.
    when: Optional[QueueWhen] = None


MLRunStatus = Literal["queued", "pending", "running", "succeeded", "failed", "cancelled", "unknown"]


class MLRun(MLRunCreate):
    id: str
    name: str
    framework: MLFramework
    task: MLTask
    node_id: str
    job_id: str
    status: MLRunStatus = "pending"
    created_at: str
    finished_at: Optional[str] = None
    output_dir: str  # on the node
    device_used: str = "cpu"
    epoch: Optional[int] = None
    epochs: Optional[int] = None
    metrics: dict[str, float] = {}
    history: list[dict[str, float]] = []
    per_class: list[dict[str, str | float | int]] = []
    summary: str = ""
    error: Optional[str] = None
    result_loaded: bool = False


class MLArtifact(BaseModel):
    path: str  # relative to the run's output dir
    size: int


# ---------------------------------------------------------------------------
# Insights: metric history and alerts
# ---------------------------------------------------------------------------

MetricRange = Literal["1h", "24h", "7d", "30d"]


class NodeMetricPoint(BaseModel):
    ts: int  # unix seconds, start of the bucket
    reachable: float  # share of samples in the bucket where the node answered (0-1)
    cpu_percent: Optional[float] = None
    load_1: Optional[float] = None
    mem_used_mb: Optional[float] = None
    mem_total_mb: Optional[float] = None
    disk_used_gb: Optional[float] = None
    disk_total_gb: Optional[float] = None
    net_rx_bps: Optional[float] = None
    net_tx_bps: Optional[float] = None
    gpu_percent: Optional[float] = None
    gpu_mem_used_mb: Optional[float] = None
    gpu_temp_c: Optional[float] = None
    containers_running: Optional[float] = None


class NodeMetricSeries(BaseModel):
    node_id: str
    range: MetricRange
    bucket_seconds: int
    points: list[NodeMetricPoint] = []


class ContainerMetricPoint(BaseModel):
    ts: int
    cpu_percent: Optional[float] = None
    mem_mb: Optional[float] = None
    net_rx_bps: Optional[float] = None
    net_tx_bps: Optional[float] = None


class ContainerMetricSeries(BaseModel):
    name: str
    avg_cpu_percent: Optional[float] = None
    avg_mem_mb: Optional[float] = None
    restarts: int = 0  # restarts seen in the range
    points: list[ContainerMetricPoint] = []


class NodeInsight(BaseModel):
    node_id: str
    node_name: str
    online: Optional[bool] = None  # from the latest sample; None before the first one
    uptime_percent: Optional[float] = None
    avg_cpu_percent: Optional[float] = None
    peak_cpu_percent: Optional[float] = None
    avg_mem_percent: Optional[float] = None
    disk_percent: Optional[float] = None
    last_sample: Optional[int] = None


class ActivityStats(BaseModel):
    total: int = 0
    failed: int = 0
    avg_minutes: Optional[float] = None


class ActivityDay(BaseModel):
    day: str  # YYYY-MM-DD (UTC)
    deploys: int = 0
    updates: int = 0
    ml_runs: int = 0
    jobs: int = 0
    failures: int = 0


class InsightsSummary(BaseModel):
    days: int
    sampling: bool
    nodes: list[NodeInsight] = []
    deploys: ActivityStats = ActivityStats()
    update_checks: ActivityStats = ActivityStats()
    update_installs: ActivityStats = ActivityStats()
    ml_runs: ActivityStats = ActivityStats()
    jobs: ActivityStats = ActivityStats()
    daily: list[ActivityDay] = []


class AlertSettings(BaseModel):
    enabled: bool = True
    notify_home_assistant: bool = True
    offline_minutes: int = Field(default=5, ge=1, le=1440)
    disk_percent: int = Field(default=90, ge=50, le=100)
    restart_count: int = Field(default=3, ge=1, le=100)
    restart_window_minutes: int = Field(default=15, ge=5, le=1440)
    # Data Health alerts
    stale_sensors: bool = True  # a tracked HA sensor stale or unavailable past its threshold
    disk_forecast_days: int = Field(default=14, ge=0, le=365)  # 0 turns the forecast alert off
    anomalies: bool = True
    anomaly_minutes: int = Field(default=15, ge=5, le=1440)
    backup_overdue: bool = True
    # Service Hub: a service's health check failing
    service_down: bool = True
    service_down_minutes: int = Field(default=5, ge=1, le=1440)


AlertKind = Literal["offline", "disk", "restarts", "stale", "forecast", "anomaly", "backup", "service"]


class AlertEvent(BaseModel):
    id: str
    key: str  # one open event per key, e.g. "disk:<node id>"
    kind: AlertKind
    node_id: str  # empty for alerts about a Home Assistant sensor or a backup job
    title: str
    message: str
    started_at: str
    resolved_at: Optional[str] = None
    notified: bool = False


# ---------------------------------------------------------------------------
# Docs: hardware, IP assignments, network links and setup notes
# ---------------------------------------------------------------------------

DocKind = Literal[
    "router", "modem", "switch", "access_point", "firewall", "server", "nas", "desktop", "laptop",
    "vm", "phone", "tablet", "tv", "console", "iot", "printer", "ups", "other",
]
IpAssignment = Literal["static", "reserved", "dhcp", "unknown"]
LinkType = Literal["ethernet", "wifi", "virtual", "other"]

_MAC_RE = re.compile(r"^[0-9a-f]{2}([:-]?[0-9a-f]{2}){5}$", re.IGNORECASE)
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class DocFields(BaseModel):
    """What the docs record about a node or a device, on top of what HomeOrch detects."""
    kind: DocKind = "other"
    ip: str = Field(default="", max_length=64)
    mac: str = Field(default="", max_length=32)
    ip_assignment: IpAssignment = "unknown"
    vlan: str = Field(default="", max_length=40)
    # The node or device this one plugs into (its uplink), for the network diagram.
    connected_to: Optional[str] = Field(default=None, max_length=64)
    link: LinkType = "ethernet"
    port: str = Field(default="", max_length=40)  # port on the uplink, e.g. "Switch port 4"
    location: str = Field(default="", max_length=120)
    manufacturer: str = Field(default="", max_length=120)
    model: str = Field(default="", max_length=120)
    serial: str = Field(default="", max_length=120)
    purchase_date: str = ""
    warranty_until: str = ""
    specs: str = Field(default="", max_length=4000)
    notes: str = Field(default="", max_length=100_000)  # Markdown

    @field_validator("ip")
    @classmethod
    def _ip_address(cls, v: str) -> str:
        v = v.strip()
        # Canonical form, so different spellings of one IPv6 address compare equal. ValueError -> 422.
        return str(ipaddress.ip_address(v)) if v else v

    @field_validator("mac")
    @classmethod
    def _mac_address(cls, v: str) -> str:
        v = v.strip()
        if not v:
            return v
        if not _MAC_RE.match(v):
            raise ValueError("MAC address must look like aa:bb:cc:dd:ee:ff")
        digits = re.sub(r"[:-]", "", v).upper()
        return ":".join(digits[i:i + 2] for i in range(0, 12, 2))

    @field_validator("purchase_date", "warranty_until")
    @classmethod
    def _iso_date(cls, v: str) -> str:
        v = v.strip()
        if v:
            if not _DATE_RE.match(v):
                raise ValueError("Dates use the YYYY-MM-DD format")
            date.fromisoformat(v)  # rejects days that don't exist, e.g. 2026-02-30
        return v

    @field_validator("connected_to")
    @classmethod
    def _blank_link(cls, v: Optional[str]) -> Optional[str]:
        return v.strip() or None if v else None


class NodeDocInfo(DocFields):
    kind: DocKind = "server"
    node_id: str = ""
    updated_at: Optional[str] = None


class DocDeviceCreate(DocFields):
    name: str = Field(min_length=1, max_length=100)


class DocDevice(DocDeviceCreate):
    id: str
    created_at: str
    updated_at: str


class DocService(BaseModel):
    id: str
    name: str
    ports: list[str] = []  # "8096/tcp"
    url: Optional[str] = None


class DocNodeFacts(BaseModel):
    """Read-only facts HomeOrch already has about a managed node."""
    hostname: str
    os_type: OsType
    status: str
    cpu_cores: int
    ram_gb: float
    disk_gb: float
    gpu: str
    docker_version: Optional[str] = None
    last_checked: Optional[str] = None
    services: list[DocService] = []


class DocEntry(DocFields):
    id: str
    source: Literal["node", "device"]
    name: str
    # Where the IP came from: typed in the docs, or the node's SSH hostname when that is an address.
    ip_source: Literal["docs", "node", "none"] = "none"
    updated_at: Optional[str] = None
    node: Optional[DocNodeFacts] = None


class DocIssue(BaseModel):
    kind: Literal["duplicate_ip", "missing_link", "link_loop", "warranty"]
    entry_ids: list[str]
    message: str


class DocsOverview(BaseModel):
    entries: list[DocEntry]
    issues: list[DocIssue]


class DocPageCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    body: str = Field(default="", max_length=200_000)  # Markdown
    entry_ids: list[str] = []  # nodes / devices this page is about
    tags: list[str] = []

    @field_validator("tags")
    @classmethod
    def _clean_tags(cls, v: list[str]) -> list[str]:
        seen: list[str] = []
        for tag in v:
            tag = tag.strip()[:40]
            if tag and tag not in seen:
                seen.append(tag)
        return seen[:20]


class DocPage(DocPageCreate):
    id: str
    created_at: str
    updated_at: str


# ---------------------------------------------------------------------------
# Backups: restic repositories, backup jobs, runs and snapshots
# ---------------------------------------------------------------------------

BackupTargetKind = Literal["node", "rest", "s3"]
BackupSourceKind = Literal["path", "volume", "homeorch"]
BackupRunKind = Literal["backup", "restore", "check"]
BackupRunStatus = Literal["running", "success", "warning", "error", "cancelled"]
DOCKER_NAME_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$"
# A value that goes on one line of a Docker env file.
_ONE_LINE = r"^[^\n\r\x00]*$"


class BackupTargetCreate(BaseModel):
    """A restic repository: a folder on one of the nodes, a restic REST server, or S3-compatible storage."""
    name: str = Field(min_length=1, max_length=80)
    kind: BackupTargetKind = "node"
    # node: the node holding the repository folder. rest / s3: the node that lists, checks and restores.
    node_id: str
    path: str = Field(default="", pattern=r"^((/|\./)[^:\x00\n]*)?$")  # node: repository folder
    url: str = Field(default="", max_length=500, pattern=r"^\S*$")  # rest:http://host:8000/repo, s3:https://host/bucket
    # Write-only: never returned by the API.
    access_key_id: Optional[str] = Field(default=None, max_length=200, pattern=_ONE_LINE)
    secret_access_key: Optional[str] = Field(default=None, max_length=200, pattern=_ONE_LINE)
    # Repository password. Generated when left empty, and only settable before the repository exists.
    password: Optional[str] = Field(default=None, max_length=200, pattern=_ONE_LINE)

    @field_validator("url")
    @classmethod
    def _repo_url(cls, v: str) -> str:
        if v and not re.match(r"^(rest:https?://|s3:)", v):
            raise ValueError("Use a restic repository URL starting with rest:http(s):// or s3:")
        return v


class BackupTarget(BackupTargetCreate):
    id: str
    created_at: str
    updated_at: str
    initialized: bool = False
    last_checked: Optional[str] = None
    last_error: Optional[str] = None
    snapshot_count: Optional[int] = None


class BackupTargetPublic(BackupTarget):
    has_password: bool = False
    has_secret_access_key: bool = False

    @classmethod
    def from_target(cls, t: BackupTarget) -> "BackupTargetPublic":
        return cls(**{**t.model_dump(), "password": None, "secret_access_key": None},
                   has_password=bool(t.password), has_secret_access_key=bool(t.secret_access_key))


class BackupSource(BaseModel):
    kind: BackupSourceKind
    # path: folder or file on the node (absolute, or ./ relative to its deploy dir). volume: Docker volume name.
    value: str = Field(default="", max_length=500)

    @field_validator("value")
    @classmethod
    def _value(cls, v: str, info) -> str:
        kind = info.data.get("kind")
        if kind == "path" and not re.match(NODE_PATH_PATTERN, v):
            raise ValueError("A path must be absolute (or start with ./) and can't contain ':'")
        if kind == "volume" and not re.match(DOCKER_NAME_PATTERN, v):
            raise ValueError(f"Not a Docker volume name: {v!r}")
        return "" if kind == "homeorch" else v


class BackupSchedule(BaseModel):
    enabled: bool = False
    days: list[Weekday] = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
    time: str = Field(default="02:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")


class BackupRetention(BaseModel):
    """restic forget --keep-* for this job's snapshots. All zero keeps everything."""
    keep_last: int = Field(default=0, ge=0, le=1000)
    keep_daily: int = Field(default=7, ge=0, le=1000)
    keep_weekly: int = Field(default=4, ge=0, le=1000)
    keep_monthly: int = Field(default=6, ge=0, le=1000)
    keep_yearly: int = Field(default=0, ge=0, le=100)
    prune: bool = True  # free the space right away (takes an exclusive lock on the repository)


class BackupJobCreate(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    node_id: str  # the node holding the data; restic runs there
    target_id: str
    sources: list[BackupSource] = Field(min_length=1, max_length=30)
    # restic --exclude patterns. Absolute ones are host paths, e.g. /srv/nextcloud/cache.
    excludes: list[str] = Field(default=[], max_length=50)
    # Stopped before the backup (and an in-place restore) and started again afterwards, e.g. databases.
    stop_containers: list[str] = Field(default=[], max_length=30)
    schedule: BackupSchedule = BackupSchedule()
    retention: BackupRetention = BackupRetention()

    @field_validator("excludes")
    @classmethod
    def _excludes(cls, v: list[str]) -> list[str]:
        out = []
        for pattern in v:
            pattern = pattern.strip()
            if not pattern:
                continue
            if len(pattern) > 300 or not re.match(_ONE_LINE, pattern):
                raise ValueError(f"Not an exclude pattern: {pattern!r}")
            out.append(pattern)
        return out

    @field_validator("stop_containers")
    @classmethod
    def _containers(cls, v: list[str]) -> list[str]:
        for name in v:
            if not re.match(DOCKER_NAME_PATTERN, name):
                raise ValueError(f"Not a container name: {name!r}")
        return list(dict.fromkeys(v))


class BackupJob(BackupJobCreate):
    id: str
    created_at: str
    updated_at: str
    last_run_id: Optional[str] = None
    last_run_at: Optional[str] = None
    last_status: Optional[BackupRunStatus] = None
    last_summary: str = ""
    last_success_at: Optional[str] = None
    last_snapshot_id: Optional[str] = None
    last_scheduled_at: Optional[str] = None  # the schedule slot last handled


class BackupJobView(BackupJob):
    node_name: str = ""
    target_name: str = ""
    next_run: Optional[str] = None
    overdue: bool = False  # scheduled, but no successful backup for longer than the schedule allows
    running_run_id: Optional[str] = None


class BackupStats(BaseModel):
    files_new: int = 0
    files_changed: int = 0
    files_unmodified: int = 0
    data_added: int = 0  # bytes added to the repository (after dedup and compression)
    total_files_processed: int = 0
    total_bytes_processed: int = 0
    duration_seconds: float = 0
    errors: int = 0  # files that couldn't be read


class BackupRun(BaseModel):
    id: str
    kind: BackupRunKind
    trigger: Literal["manual", "schedule"] = "manual"
    job_id: Optional[str] = None
    target_id: str
    node_id: str
    started_at: str
    finished_at: Optional[str] = None
    status: BackupRunStatus = "running"
    summary: str = ""
    snapshot_id: Optional[str] = None
    stats: Optional[BackupStats] = None
    log: str = ""


class BackupSnapshot(BaseModel):
    id: str
    short_id: str
    time: str
    hostname: str
    node_id: Optional[str] = None  # the node it came from, when it is still known
    job_id: Optional[str] = None
    paths: list[str] = []
    tags: list[str] = []
    files: Optional[int] = None
    size: Optional[int] = None  # bytes processed by that backup


class BackupOverview(BaseModel):
    jobs: list[BackupJobView]
    targets: list[BackupTargetPublic]
    running: list[BackupRun]


class RestoreRequest(BaseModel):
    snapshot_id: str = Field(pattern=r"^[0-9a-f]{8,64}$")
    # Where to run the restore. Defaults to the node the snapshot came from.
    node_id: Optional[str] = None
    # folder: into a new folder on the node. in_place: back where the files came from (overwrites them).
    mode: Literal["folder", "in_place"] = "folder"
    target_path: str = Field(default="", pattern=r"^((/|\./)[^:\x00\n]*)?$")  # folder mode
    # Only this path from the snapshot (as listed in the snapshot, e.g. /hostfs/srv/data/photos).
    include: str = Field(default="", max_length=500, pattern=r"^(/[^\x00\n]*)?$")


# ---------------------------------------------------------------------------
# Files
# ---------------------------------------------------------------------------

class FileRoot(BaseModel):
    label: str
    path: str


class FileNodeInfo(BaseModel):
    node_id: str
    home: str
    windows: bool = False
    roots: list[FileRoot] = []
    # root: already root; ready: root sessions work; setup: needs "Enable root access";
    # windows: n/a (admins have full access); unsupported: no sftp-server / local node.
    root_access: Literal["root", "ready", "setup", "windows", "unsupported"] = "unsupported"


class FileEntry(BaseModel):
    name: str
    path: str
    kind: Literal["dir", "file", "link", "other"]
    size: Optional[int] = None
    modified: Optional[str] = None
    mode: Optional[str] = None
    # For links: what they point at ("broken" when the target is missing).
    target_kind: Optional[Literal["dir", "file", "link", "other", "broken"]] = None
    # Dotfiles, and on Windows the usual hidden/system names (SFTP can't report the attribute).
    hidden: bool = False


class FileListing(BaseModel):
    path: str
    parent: Optional[str] = None
    windows: bool = False
    entries: list[FileEntry] = []


class FilePreview(BaseModel):
    path: str
    size: int
    truncated: bool
    binary: bool
    text: str


class FilePathRequest(BaseModel):
    path: str = Field(min_length=1, max_length=4096)
    as_root: bool = False


class FileRenameRequest(BaseModel):
    source: str = Field(min_length=1, max_length=4096)
    destination: str = Field(min_length=1, max_length=4096)
    as_root: bool = False


class FileDeleteRequest(BaseModel):
    paths: list[str] = Field(min_length=1, max_length=500)
    as_root: bool = False


class FileRootAccessRequest(BaseModel):
    sudo_password: Optional[str] = None


class FileTransferRequest(BaseModel):
    src_node_id: str
    sources: list[str] = Field(min_length=1, max_length=500)
    dst_node_id: str
    destination: str = Field(min_length=1, max_length=4096)
    mode: Literal["copy", "move"] = "copy"
    on_conflict: Literal["skip", "overwrite", "rename"] = "skip"
    src_as_root: bool = False
    dst_as_root: bool = False
    # Name to give a source in the destination (a retry reuses the "(copy)" names first chosen).
    targets: dict[str, str] = {}

    @field_validator("targets")
    @classmethod
    def _plain_names(cls, v: dict[str, str]) -> dict[str, str]:
        for name in v.values():
            if not name or name in (".", "..") or "/" in name or "\x00" in name:
                raise ValueError(f"Invalid target name: {name!r}")
        return v


class FileTransfer(BaseModel):
    id: str
    mode: Literal["copy", "move"]
    status: Literal["scanning", "running", "done", "done_with_errors", "failed", "cancelled"]
    src_node_id: str
    src_node_name: str
    dst_node_id: str
    dst_node_name: str
    sources: list[str]
    destination: str
    on_conflict: Literal["skip", "overwrite", "rename"]
    label: str = ""
    files_total: int = 0
    files_done: int = 0
    skipped: int = 0
    bytes_total: int = 0
    bytes_done: int = 0
    current: Optional[str] = None
    errors: list[str] = []
    started_at: str
    finished_at: Optional[str] = None
    src_as_root: bool = False
    dst_as_root: bool = False
    targets: dict[str, str] = {}


# ---------------------------------------------------------------------------
# AI agents (Hermes Agent, Pi coding agent)
# ---------------------------------------------------------------------------

AgentKind = Literal["hermes", "pi"]
# Hermes and Pi both accept letters, digits, ".", "_" and "-", starting and ending alphanumeric.
AGENT_SESSION_PATTERN = r"^[A-Za-z0-9](?:[A-Za-z0-9._-]{0,62}[A-Za-z0-9])?$"


class AgentInfo(BaseModel):
    service_id: str
    name: str
    kind: AgentKind
    placed: bool = False
    node_id: Optional[str] = None
    node_name: Optional[str] = None
    api_url: Optional[str] = None
    dashboard_url: Optional[str] = None


class AgentStatus(BaseModel):
    service_id: str
    container: Optional[str] = None  # Docker state: running, exited... None when not created
    healthy: bool = False
    detail: Optional[str] = None
    version: Optional[str] = None
    provider: Optional[str] = None
    model: Optional[str] = None
    base_url: Optional[str] = None
    # Cloud providers HomeOrch holds an API key for, e.g. ["anthropic"].
    cloud_keys: list[str] = []
    # Hermes only: whether it holds a ChatGPT (openai-codex) sign-in.
    chatgpt_signed_in: bool = False


class AgentChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=20000)
    session_id: str = Field(pattern=AGENT_SESSION_PATTERN)


class AgentModelRequest(BaseModel):
    """Point an agent at an LLM endpoint HomeOrch knows (deployed or registered)."""
    endpoint_id: str
    model: str = Field(min_length=1, max_length=200, pattern=r"^[^\s\x00-\x1f]+$")


CloudProvider = Literal["anthropic", "openai", "gemini", "openrouter"]


class AgentChatGPTModelRequest(BaseModel):
    """Use a model through Hermes' ChatGPT account sign-in."""
    model: str = Field(min_length=1, max_length=200, pattern=r"^[^\s\x00-\x1f]+$")


class AgentCloudModelRequest(BaseModel):
    """Use a cloud provider's model. A blank api_key keeps the key HomeOrch already stores for it."""
    provider: CloudProvider
    model: str = Field(min_length=1, max_length=200, pattern=r"^[^\s\x00-\x1f]+$")
    api_key: str = Field(default="", max_length=500, pattern=r"^[^\s\x00-\x1f]*$")


class AgentDashboardLogin(BaseModel):
    url: Optional[str] = None
    username: str
    password: str


# ---------------------------------------------------------------------------
# Data Health: quality checks, trends, anomalies and the weekly digest
# ---------------------------------------------------------------------------

ENTITY_ID_PATTERN = r"^[a-z_]+\.[a-z0-9_]+$"


class TrackedSensor(BaseModel):
    entity_id: str = Field(pattern=ENTITY_ID_PATTERN)
    label: str = Field(default="", max_length=80)
    unit: str = Field(default="", max_length=20)  # filled in from Home Assistant when left empty
    # Values outside these are flagged; None leaves that side open (defaults come from the unit).
    min_value: Optional[float] = None
    max_value: Optional[float] = None
    # Stale: Home Assistant has had no report from it for this long.
    stale_minutes: int = Field(default=60, ge=1, le=10080)
    # Stuck: still reporting, but the value hasn't changed for this long. None = don't check.
    stuck_hours: Optional[int] = Field(default=None, ge=1, le=720)


DigestLLMKind = Literal["none", "endpoint", "openai_compatible"]


class DigestLLM(BaseModel):
    kind: DigestLLMKind = "none"
    service_id: Optional[str] = None  # an LLM endpoint HomeOrch knows (kind "endpoint")
    base_url: str = Field(default="", pattern=r"^(https?://[^\s]+)?$")  # kind "openai_compatible"
    model: str = Field(default="", max_length=200)
    api_key: Optional[str] = None  # write-only, kept as a secret


class DataHealthSettings(BaseModel):
    sensors: list[TrackedSensor] = Field(default_factory=list, max_length=200)
    digest_enabled: bool = True
    digest_weekday: int = Field(default=0, ge=0, le=6)  # 0 = Monday, local time (TZ)
    digest_hour: int = Field(default=8, ge=0, le=23)
    digest_notify: bool = True
    # e.g. "notify.mobile_app_pixel_8" for a phone push; empty = an HA persistent notification
    digest_notify_service: str = Field(default="", pattern=r"^(notify\.[a-z0-9_]+)?$")
    llm: DigestLLM = DigestLLM()


class DataHealthSettingsPublic(DataHealthSettings):
    has_api_key: bool = False


HealthStatus = Literal["pass", "warn", "fail", "unknown"]
SourceKind = Literal["node", "container", "sensor", "backup"]
IssueKind = Literal[
    "gap", "stale", "stuck", "unavailable", "out_of_range", "spike", "duplicate",
    "backup_overdue", "backup_failed", "restarts",
]
GapCause = Literal["homeorch_off", "offline", "unavailable", "missing"]


class QualityIssue(BaseModel):
    kind: IssueKind
    severity: Literal["warn", "fail"]
    message: str
    ts: Optional[int] = None


class DataGap(BaseModel):
    start: int  # unix seconds
    end: int
    cause: GapCause


class Anomaly(BaseModel):
    source_id: str
    source_name: str
    metric: str
    label: str
    unit: str = ""
    ts: int
    value: float
    expected: float
    low: float
    high: float
    started: int
    ongoing: bool = True


class SourceHealth(BaseModel):
    id: str  # node:<id> | container:<node id>/<name> | sensor:<entity id> | backup:<job id>
    kind: SourceKind
    name: str
    node_id: Optional[str] = None
    status: HealthStatus = "unknown"
    score: Optional[int] = None
    coverage_24h: Optional[float] = None  # 0-1
    coverage_7d: Optional[float] = None
    coverage_30d: Optional[float] = None
    last_seen: Optional[int] = None
    last_value: Optional[float] = None
    last_state: Optional[str] = None
    unit: str = ""
    issues: list[QualityIssue] = []
    gaps: list[DataGap] = []  # the last 7 days, newest first


class HealthDay(BaseModel):
    day: str  # YYYY-MM-DD, local time
    score: int


class Trend(BaseModel):
    source_id: str
    source_name: str
    metric: str
    label: str
    unit: str = ""
    current: Optional[float] = None
    slope_per_day: Optional[float] = None
    limit: Optional[float] = None
    days_to_limit: Optional[float] = None
    points: list[tuple[int, float]] = []  # daily (ts, value), oldest first


class WeekComparison(BaseModel):
    source_id: str
    source_name: str
    metric: str
    label: str
    unit: str = ""
    this_week: Optional[float] = None
    last_week: Optional[float] = None
    change_percent: Optional[float] = None


class DataHealthTrends(BaseModel):
    trends: list[Trend] = []
    comparisons: list[WeekComparison] = []


class Digest(BaseModel):
    id: str
    created_at: str
    period_start: int
    period_end: int
    score: Optional[int] = None
    facts: list[str] = []
    summary: str = ""
    model: str = ""  # "" when the summary is the built-in template
    llm_error: str = ""
    sent: bool = False


class DataHealthOverview(BaseModel):
    generated_at: Optional[int] = None
    sampling: bool = True
    score: Optional[int] = None
    status: HealthStatus = "unknown"
    homeorch_uptime_24h: Optional[float] = None
    counts: dict[str, int] = {}
    sources: list[SourceHealth] = []
    anomalies: list[Anomaly] = []
    score_history: list[HealthDay] = []
    latest_digest: Optional[Digest] = None
    sensors_configured: int = 0
    ha_error: str = ""


class SeriesLine(BaseModel):
    label: str
    unit: str = ""
    values: list[Optional[float]] = []


class SourceSeries(BaseModel):
    source_id: str
    name: str
    bucket_seconds: int
    ts: list[int] = []
    lines: list[SeriesLine] = []
    gaps: list[DataGap] = []
    anomalies: list[Anomaly] = []


class HAEntityOption(BaseModel):
    entity_id: str
    name: str
    state: str = ""
    unit: str = ""
    device_class: str = ""


# ---------------------------------------------------------------------------
# Service Hub (connectors at work)
# ---------------------------------------------------------------------------

# up: the check passed. down: the container runs but the check failed. stopped: the container
# exists and isn't running. missing: no such container on the node. unknown: not checked yet,
# or the node can't be reached.
HealthStatus = Literal["up", "down", "stopped", "missing", "unknown"]


class ServiceHealth(BaseModel):
    status: HealthStatus = "unknown"
    detail: str = ""
    latency_ms: Optional[float] = None
    checked_at: Optional[str] = None
    since: Optional[str] = None  # when the status last changed


class WidgetValue(BaseModel):
    label: str
    value: Optional[float] = None
    text: str = ""  # formatted for the card
    error: Optional[str] = None


class BackupCoverage(BaseModel):
    paths: list[str] = []          # folders on the node the service keeps its data in
    covered_by: list[str] = []     # backup jobs that include all of them
    stop: bool = False             # the job should stop the container while it copies
    volumes: list[str] = []        # Docker volumes (adopted containers)


class ServiceHubItem(BaseModel):
    id: str
    name: str
    category: str
    kind: Literal["service", "external"] = "service"
    node_id: Optional[str] = None
    node_name: str = ""
    container: Optional[str] = None
    adopted: bool = False
    web_url: Optional[str] = None
    check: str = ""                # what the health check does, in words
    health: ServiceHealth = ServiceHealth()
    uptime_24h: Optional[float] = None  # % of checks that passed
    credential: Literal["none", "ok", "missing"] = "none"
    credential_kind: str = "none"
    credential_help: str = ""
    widgets: list[str] = []        # labels; values come from /widgets
    actions: list[ConnectorAction] = []
    can_restart: bool = False
    backup: Optional[BackupCoverage] = None
    cpu_percent: Optional[float] = None  # average over the last hour (Insights)
    mem_mb: Optional[float] = None


class ServiceHubView(BaseModel):
    items: list[ServiceHubItem]
    counts: dict[str, int] = {}
    checks_enabled: bool = True


class UnmanagedContainer(BaseModel):
    node_id: str
    node_name: str
    name: str
    image: str
    state: str
    ports: str = ""
    compose_project: Optional[str] = None
    match_id: Optional[str] = None     # the catalog service it looks like
    match_name: Optional[str] = None
    match_taken: Optional[str] = None  # why it can't be adopted as that service


class AdoptRequest(BaseModel):
    node_id: str
    container: str = Field(pattern=DOCKER_NAME_PATTERN)
    # Adopt as this catalog service; empty: as a new custom service built from the container.
    service_id: Optional[str] = None
    new_id: Optional[str] = Field(default=None, pattern=r"^[a-z0-9][a-z0-9_-]{0,62}$")


class ComposeImportRequest(BaseModel):
    yaml: str = Field(default="", max_length=512_000)
    url: str = Field(default="", max_length=500)


class ComposeImportResult(BaseModel):
    templates: list[ServiceTemplate]
    warnings: list[str] = []
    conflicts: list[str] = []  # ids already in the catalog


class CredentialInput(BaseModel):
    value: str = Field(min_length=1, max_length=500, pattern=r"^[^\n\r\x00]*$")


# ---------------------------------------------------------------------------
# Access: home names behind a reverse proxy, DNS records, exposure audit
# ---------------------------------------------------------------------------

_DOMAIN = r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+$"
_LABEL = r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$"
_UPSTREAM = r"^[A-Za-z0-9.\-\[\]:]{1,200}:[0-9]{1,5}$"


class AccessConfig(BaseModel):
    """How services get names: <name>.<domain>, served by Caddy with HTTPS."""
    domain: str = Field(default="home.arpa", pattern=_DOMAIN, max_length=200)
    # internal: Caddy's own certificate authority (install its root once per device). off: plain http names.
    tls: Literal["internal", "off"] = "internal"
    names: dict[str, str] = {}            # service id -> name (the part before the domain)
    hidden: list[str] = []                # service ids left out of the proxy
    homeorch_upstream: str = Field(default="", pattern=r"^$|" + _UPSTREAM[1:])  # host:port of HomeOrch itself
    managed_records: list[list[str]] = []  # [name, answer] rewrites HomeOrch added to AdGuard; it only removes those
    applied_https: list[str] = []         # service ids Caddy served over HTTPS at the last successful Apply


class AccessConfigUpdate(BaseModel):
    domain: Optional[str] = Field(default=None, pattern=_DOMAIN, max_length=200)
    tls: Optional[Literal["internal", "off"]] = None
    names: Optional[dict[str, str]] = None
    hidden: Optional[list[str]] = None
    homeorch_upstream: Optional[str] = Field(default=None, pattern=r"^$|" + _UPSTREAM[1:])


class AccessRoute(BaseModel):
    service_id: str
    service_name: str
    name: str                             # full host name, e.g. jellyfin.home.arpa
    url: str                              # https://jellyfin.home.arpa
    upstream: str                         # 10.0.0.93:8096
    node_name: str = ""
    enabled: bool = True
    login: str = "unknown"
    note: str = ""


class AccessView(BaseModel):
    config: AccessConfig
    routes: list[AccessRoute]
    proxy: Optional[dict] = None          # {service_id, node_name, host, running} when Caddy is placed
    caddyfile: str
    hosts_file: str                       # the same names as hosts-file lines, for devices without the DNS
    dns: Optional[dict] = None            # {service_id, node_name, answer} when AdGuard Home is placed
    warnings: list[str] = []


class DnsChange(BaseModel):
    action: Literal["add", "change", "remove", "keep", "conflict"]
    domain: str
    answer: str
    old_answer: Optional[str] = None


class DnsPlan(BaseModel):
    changes: list[DnsChange]
    other_records: int = 0                # records under the domain HomeOrch didn't add; never touched
    applied: bool = False
    message: str = ""


ExposureSeverity = Literal["critical", "high", "medium", "low", "info"]


class ExposureFinding(BaseModel):
    severity: ExposureSeverity
    title: str
    detail: str
    fix: str = ""
    node_name: str = ""
    service_id: Optional[str] = None
    port: Optional[int] = None
    bind: str = ""                        # 0.0.0.0, 127.0.0.1, a LAN address, or "internet" for router forwards


class ExposedPort(BaseModel):
    node_name: str
    port: int
    protocol: str = "tcp"
    bind: str = "0.0.0.0"
    source: Literal["container", "host", "router"] = "container"
    owner: str = ""                       # container or process name
    service_id: Optional[str] = None
    login: str = "unknown"
    proxied: bool = False                 # also reachable by an HTTPS name


class ExposureReport(BaseModel):
    checked_at: str
    findings: list[ExposureFinding]
    ports: list[ExposedPort]
    router: dict = {}                     # {checked: bool, reachable: bool, detail: str, forwards: int}
    unreachable_nodes: list[str] = []
    counts: dict[str, int] = {}


PackInstallResult.model_rebuild()

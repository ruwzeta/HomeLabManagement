"""
Docker and host inspection on top of the Executor abstraction.

Everything here shells out to the ``docker`` CLI (and a few standard Linux
tools) on the target node, so no agent needs to be installed on the hosts.
"""
import json
import re
import shlex
import threading
from typing import Any, Dict, Iterator, List, Optional

from app.models import (
    ContainerInfo,
    ContainerStats,
    DiscoveredFacts,
    GpuContainer,
    GpuMetrics,
    HostMetrics,
    Node,
    SSHTestResult,
)
from app.services import executor as ex, host_agent

CONTAINER_REF_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}$")
CONTAINER_ACTIONS = {"start", "stop", "restart", "pause", "unpause", "kill"}


class DockerError(Exception):
    pass


def validate_container_ref(ref: str) -> str:
    if not CONTAINER_REF_RE.match(ref):
        raise DockerError(f"Invalid container reference: {ref!r}")
    return ref


def _parse_json_lines(output: str) -> List[Dict[str, Any]]:
    rows = []
    for line in output.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return rows


def _parse_labels(raw: str) -> Dict[str, str]:
    labels: Dict[str, str] = {}
    for part in (raw or "").split(","):
        if "=" in part:
            k, v = part.split("=", 1)
            labels[k.strip()] = v.strip()
    return labels


def _to_float(value: Any) -> Optional[float]:
    try:
        return float(str(value).strip().rstrip("%"))
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------------------
# Connectivity
# ---------------------------------------------------------------------------

def test_connection(node: Node) -> SSHTestResult:
    try:
        executor = ex.get_executor(node, timeout=5)
    except ex.ExecutorError as e:
        return SSHTestResult(success=False, message=str(e))

    with executor:
        os_release = executor.run(". /etc/os-release 2>/dev/null && echo \"$PRETTY_NAME\"").stdout.strip() or "Linux"
        docker = executor.run("docker --version")
        compose = executor.run("docker compose version")
        daemon = executor.run("docker info --format '{{.ServerVersion}}'")
        load = executor.run("uptime").stdout.strip()

    docker_ver = docker.stdout.strip() if docker.ok else None
    msg = f"Connected successfully! OS: {os_release}."
    if not docker_ver:
        msg += " Docker not detected in PATH."
    elif not daemon.ok:
        msg += f" {docker_ver}, but the daemon is not accessible: {daemon.stderr.strip()[:200]}"
    else:
        msg += f" {docker_ver}."

    return SSHTestResult(
        success=True,
        message=msg,
        docker_installed=bool(docker_ver),
        docker_compose_installed=compose.ok,
        docker_version=docker_ver,
        os_release=os_release,
        system_load=load,
    )


# ---------------------------------------------------------------------------
# Hardware discovery
# ---------------------------------------------------------------------------

def _discovery_script(node: Node) -> str:
    deploy_dir = shlex.quote(node.deploy_dir)
    return "\n".join([
        "echo \"OS=$(. /etc/os-release 2>/dev/null; echo $PRETTY_NAME)\"",
        "echo \"CPU=$(nproc 2>/dev/null)\"",
        "echo \"MEM_KB=$(awk '/MemTotal/ {print $2}' /proc/meminfo 2>/dev/null)\"",
        f"echo \"DISK_KB=$( (df -Pk {deploy_dir} 2>/dev/null || df -Pk / 2>/dev/null) | awk 'NR==2 {{print $2}}')\"",
        "echo \"DOCKER=$(docker --version 2>/dev/null)\"",
        "echo \"COMPOSE=$(docker compose version --short 2>/dev/null)\"",
        "echo \"DOCKER_INFO=$(docker info --format '{{.NCPU}} {{.MemTotal}}' 2>/dev/null)\"",
        "echo \"RUNTIMES=$(docker info --format '{{json .Runtimes}}' 2>/dev/null)\"",
        "if command -v nvidia-smi >/dev/null 2>&1; then "
        "nvidia-smi --query-gpu=name,memory.total --format=csv,noheader,nounits 2>/dev/null | sed 's/^/NVIDIA=/'; fi",
        "[ -e /dev/dri ] && echo DRI=1",
        "[ -e /dev/kfd ] && echo KFD=1",
        "lspci 2>/dev/null | grep -iE 'vga|3d|display' | sed 's/^/PCI=/'",
        "true",
    ])


def parse_discovery(output: str, prefer_docker_info: bool = False) -> DiscoveredFacts:
    values: Dict[str, List[str]] = {}
    for line in output.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            values.setdefault(k.strip(), []).append(v.strip())

    def first(key: str) -> str:
        return (values.get(key) or [""])[0]

    facts = DiscoveredFacts(os_release=first("OS") or None)

    cpu = first("CPU")
    mem_kb = _to_float(first("MEM_KB"))
    docker_info = first("DOCKER_INFO").split()
    if prefer_docker_info and len(docker_info) == 2:
        # Inside a container /proc may be limited; the daemon reports the host.
        cpu = docker_info[0]
        host_mem = _to_float(docker_info[1])
        mem_kb = host_mem / 1024 if host_mem else mem_kb
    if cpu.isdigit():
        facts.cpu_cores = int(cpu)
    if mem_kb:
        facts.ram_gb = round(mem_kb / 1024 / 1024, 1)
    disk_kb = _to_float(first("DISK_KB"))
    if disk_kb:
        facts.disk_gb = round(disk_kb / 1024 / 1024, 1)

    facts.docker_version = first("DOCKER") or None
    facts.compose_version = first("COMPOSE") or None

    nvidia = values.get("NVIDIA", [])
    pci = values.get("PCI", [])
    runtimes = first("RUNTIMES").lower()
    if nvidia:
        names = []
        vram = []
        for row in nvidia:
            parts = [p.strip() for p in row.split(",")]
            names.append(parts[0])
            if len(parts) > 1 and _to_float(parts[1]):
                vram.append(_to_float(parts[1]) or 0)
        facts.gpu_vendor = "nvidia"
        facts.gpu_count = len(nvidia)
        facts.gpu_info = names[0] + (f" x{len(names)}" if len(names) > 1 else "")
        facts.gpu_vram_gb = round(min(vram) / 1024, 1) if vram else 0.0
    elif any("nvidia" in p.lower() for p in pci) or "nvidia" in runtimes:
        nv = [p for p in pci if "nvidia" in p.lower()]
        facts.gpu_vendor = "nvidia"
        facts.gpu_count = max(len(nv), 1)
        facts.gpu_info = (nv[0].split(":", 2)[-1].strip() if nv else "NVIDIA GPU") + " (nvidia-smi unavailable)"
    elif first("KFD") or any("advanced micro" in p.lower() or "amd/ati" in p.lower() for p in pci):
        amd = [p for p in pci if "advanced micro" in p.lower() or "amd/ati" in p.lower()]
        facts.gpu_vendor = "amd"
        facts.gpu_count = max(len(amd), 1)
        facts.gpu_info = amd[0].split(":", 2)[-1].strip() if amd else "AMD GPU (ROCm)"
    elif first("DRI") and (any("intel" in p.lower() for p in pci) or not pci):
        intel = [p for p in pci if "intel" in p.lower()]
        facts.gpu_vendor = "intel"
        facts.gpu_count = 1
        facts.gpu_info = (intel[0].split(":", 2)[-1].strip() if intel else "Intel iGPU") + " (QuickSync / VA-API)"
    return facts


def discover_facts(node: Node) -> DiscoveredFacts:
    with ex.get_executor(node) as executor:
        result = executor.run(_discovery_script(node))
    facts = parse_discovery(result.stdout, prefer_docker_info=node.connection_type == "local")
    if node.connection_type == "local" and not facts.gpu_vram_gb:
        gpus, _ = host_agent.read_gpus()
        if gpus:
            apply_host_gpus(facts, gpus)
    return facts


def apply_host_gpus(target: DiscoveredFacts | Node, gpus: List[GpuMetrics]) -> None:
    """Records GPUs the host agent reported on the machine HomeOrch runs on."""
    vram = [g.memory_total_mb for g in gpus if g.memory_total_mb]
    target.gpu_vendor = "nvidia"
    target.gpu_count = len(gpus)
    target.gpu_info = gpus[0].name + (f" x{len(gpus)}" if len(gpus) > 1 else "")
    target.gpu_vram_gb = round(min(vram) / 1024, 1) if vram else 0.0
    if isinstance(target, Node):
        target.has_gpu = True


def fill_host_gpus(node: Node, metrics: HostMetrics) -> HostMetrics:
    """nvidia-smi can't run in HomeOrch's container, so ask the host agent for this machine's GPUs."""
    if metrics.reachable and not metrics.gpus and node.connection_type == "local" and node.gpu_vendor == "nvidia":
        metrics.gpus, metrics.gpu_error = host_agent.read_gpus()
    return metrics


def apply_facts(node: Node, facts: DiscoveredFacts) -> Node:
    if facts.cpu_cores:
        node.cpu_cores = facts.cpu_cores
    if facts.ram_gb:
        node.ram_gb = facts.ram_gb
    if facts.disk_gb:
        node.disk_gb = facts.disk_gb
    node.gpu_vendor = facts.gpu_vendor
    node.gpu_count = facts.gpu_count
    node.gpu_info = facts.gpu_info
    node.gpu_vram_gb = facts.gpu_vram_gb
    node.has_gpu = facts.gpu_vendor != "none"
    if facts.docker_version:
        node.docker_version = facts.docker_version
    return node


# ---------------------------------------------------------------------------
# Live metrics
# ---------------------------------------------------------------------------

_SECTION = "@@HOMEORCH@@"
# Loopback, Docker and VM bridges: counting them would double-count container traffic.
VIRTUAL_IFACE_PREFIXES = ("lo", "veth", "docker", "br-", "virbr", "vnet", "cni", "flannel", "cali", "tun", "tap")


def _metrics_script(node: Node) -> str:
    deploy_dir = shlex.quote(node.deploy_dir)
    parts = [
        "cat /proc/loadavg",
        "grep -E '^(MemTotal|MemAvailable):' /proc/meminfo",
        f"(df -Pk {deploy_dir} 2>/dev/null || df -Pk /) | awk 'NR==2 {{print $2, $3}}'",
        "cat /proc/uptime",
        "nproc",
        "docker ps -q 2>/dev/null | wc -l",
        "nvidia-smi --query-gpu=index,name,utilization.gpu,memory.used,memory.total,temperature.gpu,power.draw "
        "--format=csv,noheader,nounits 2>/dev/null || true",
        "head -1 /proc/stat",
        "cat /proc/net/dev",
    ]
    return f"; echo {_SECTION}; ".join(parts)


def parse_metrics(node_id: str, output: str) -> HostMetrics:
    sections = output.split(_SECTION)
    sections += [""] * (9 - len(sections))
    m = HostMetrics(node_id=node_id, reachable=True)

    load = sections[0].split()
    if len(load) >= 3:
        m.load_1, m.load_5, m.load_15 = (_to_float(x) for x in load[:3])

    mem: Dict[str, float] = {}
    for line in sections[1].splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            mem[k.strip()] = _to_float(v.strip().split()[0]) or 0.0
    if "MemTotal" in mem:
        m.mem_total_mb = round(mem["MemTotal"] / 1024, 1)
        if "MemAvailable" in mem:
            m.mem_used_mb = round((mem["MemTotal"] - mem["MemAvailable"]) / 1024, 1)

    disk = sections[2].split()
    if len(disk) >= 2:
        total, used = _to_float(disk[0]), _to_float(disk[1])
        m.disk_total_gb = round(total / 1024 / 1024, 1) if total else None
        m.disk_used_gb = round(used / 1024 / 1024, 1) if used is not None else None

    uptime = sections[3].split()
    if uptime:
        m.uptime_seconds = _to_float(uptime[0])

    cores = sections[4].strip()
    if cores.isdigit():
        m.cpu_cores = int(cores)

    running = sections[5].strip()
    if running.isdigit():
        m.containers_running = int(running)

    for line in sections[6].splitlines():
        cols = [c.strip() for c in line.split(",")]
        if len(cols) < 7 or not cols[0].isdigit():
            continue
        m.gpus.append(GpuMetrics(
            index=int(cols[0]),
            name=cols[1],
            utilization_percent=_to_float(cols[2]),
            memory_used_mb=_to_float(cols[3]),
            memory_total_mb=_to_float(cols[4]),
            temperature_c=_to_float(cols[5]),
            power_w=_to_float(cols[6]),
        ))

    cpu = sections[7].split()
    if len(cpu) >= 5 and cpu[0] == "cpu":
        ticks = [int(x) for x in cpu[1:] if x.isdigit()]
        m.cpu_ticks_total = sum(ticks[:8])  # guest time is already counted in user
        m.cpu_ticks_idle = sum(ticks[3:5])  # idle + iowait

    rx = tx = 0
    seen = False
    for line in sections[8].splitlines():
        if ":" not in line:
            continue
        iface, data = line.split(":", 1)
        if iface.strip().startswith(VIRTUAL_IFACE_PREFIXES):
            continue
        cols = data.split()
        if len(cols) >= 9 and cols[0].isdigit() and cols[8].isdigit():
            rx += int(cols[0])
            tx += int(cols[8])
            seen = True
    if seen:
        m.net_rx_bytes, m.net_tx_bytes = rx, tx
    return m


def host_metrics(node: Node) -> HostMetrics:
    try:
        with ex.get_executor(node, timeout=5) as executor:
            result = executor.run(_metrics_script(node), timeout=15)
    except ex.ExecutorError as e:
        return HostMetrics(node_id=node.id, reachable=False, error=str(e))
    return fill_host_gpus(node, parse_metrics(node.id, result.stdout))


# ---------------------------------------------------------------------------
# Containers
# ---------------------------------------------------------------------------

def _require_ok(result: ex.CommandResult, what: str) -> str:
    if not result.ok:
        raise DockerError(f"{what} failed: {(result.stderr or result.stdout).strip()[:500]}")
    return result.stdout


def list_containers(node: Node, include_stopped: bool = True) -> List[ContainerInfo]:
    flag = " -a" if include_stopped else ""
    with ex.get_executor(node) as executor:
        out = _require_ok(executor.run(f"docker ps{flag} --no-trunc --format '{{{{json .}}}}'"), "docker ps")

    containers = []
    for row in _parse_json_lines(out):
        labels = _parse_labels(row.get("Labels", ""))
        containers.append(ContainerInfo(
            id=str(row.get("ID", ""))[:12],
            name=str(row.get("Names", "")),
            image=str(row.get("Image", "")),
            state=str(row.get("State", "")).lower(),
            status=str(row.get("Status", "")),
            ports=str(row.get("Ports", "")),
            created=str(row.get("CreatedAt", "")),
            compose_project=labels.get("com.docker.compose.project"),
            compose_service=labels.get("com.docker.compose.service"),
            job_id=labels.get("homeorch.job"),
        ))
    containers.sort(key=lambda c: (c.state != "running", c.name))
    return containers


_GPU_INSPECT = ('{"name":{{json .Name}},"image":{{json .Config.Image}},"runtime":{{json .HostConfig.Runtime}},'
                '"requests":{{json .HostConfig.DeviceRequests}},"env":{{json .Config.Env}},'
                '"labels":{{json .Config.Labels}}}')


def _uses_nvidia(row: Dict[str, Any]) -> bool:
    for request in row.get("requests") or []:
        capabilities = [c for group in request.get("Capabilities") or [] for c in group]
        if request.get("Driver") == "nvidia" or "gpu" in capabilities:
            return True
    # The nvidia runtime can be a node's default, so also look at what the container asks it for.
    if row.get("runtime") == "nvidia":
        env = dict(e.split("=", 1) for e in row.get("env") or [] if "=" in e)
        return env.get("NVIDIA_VISIBLE_DEVICES", "void") not in ("", "void", "none")
    return False


def list_gpu_containers(node: Node) -> List[GpuContainer]:
    """Running containers that were given an NVIDIA GPU."""
    command = f"docker ps -q | xargs -r docker inspect --format {shlex.quote(_GPU_INSPECT)}"
    with ex.get_executor(node) as executor:
        result = executor.run(command, timeout=30)
    rows = _parse_json_lines(result.stdout)
    if not rows:
        _require_ok(result, "docker inspect")  # one container vanishing mid-listing is not an error
    found = []
    for row in rows:
        if _uses_nvidia(row):
            labels = row.get("labels") or {}
            found.append(GpuContainer(name=str(row.get("name", "")).lstrip("/"), image=str(row.get("image", "")),
                                      job_id=labels.get("homeorch.job"),
                                      service=labels.get("com.docker.compose.service")))
    return sorted(found, key=lambda c: c.name)


def container_action(node: Node, ref: str, action: str) -> str:
    validate_container_ref(ref)
    if action not in CONTAINER_ACTIONS:
        raise DockerError(f"Unsupported action: {action}")
    with ex.get_executor(node) as executor:
        return _require_ok(executor.run(f"docker {action} {shlex.quote(ref)}", timeout=60), f"docker {action}").strip()


def remove_container(node: Node, ref: str, force: bool = False) -> str:
    validate_container_ref(ref)
    flag = " -f" if force else ""
    with ex.get_executor(node) as executor:
        return _require_ok(executor.run(f"docker rm{flag} {shlex.quote(ref)}", timeout=60), "docker rm").strip()


def container_logs(node: Node, ref: str, tail: int = 200) -> str:
    validate_container_ref(ref)
    tail = max(1, min(int(tail), 10000))
    with ex.get_executor(node) as executor:
        result = executor.run(f"docker logs --tail {tail} {shlex.quote(ref)} 2>&1", timeout=30)
    return _require_ok(result, "docker logs")


def follow_container_logs(node: Node, ref: str, tail: int, stop: threading.Event) -> Iterator[str]:
    validate_container_ref(ref)
    tail = max(1, min(int(tail), 10000))
    with ex.get_executor(node) as executor:
        for line in executor.stream(f"docker logs -f --tail {tail} {shlex.quote(ref)} 2>&1", stop=stop):
            if ex.parse_exit_marker(line) is None:
                yield line


def parse_container_stats(out: str) -> List[ContainerStats]:
    stats = []
    for row in _parse_json_lines(out):
        pids = str(row.get("PIDs", "")).strip()
        stats.append(ContainerStats(
            id=str(row.get("ID", ""))[:12],
            name=str(row.get("Name", "")),
            cpu_percent=_to_float(row.get("CPUPerc")),
            mem_usage=str(row.get("MemUsage", "")),
            mem_percent=_to_float(row.get("MemPerc")),
            net_io=str(row.get("NetIO", "")),
            block_io=str(row.get("BlockIO", "")),
            pids=int(pids) if pids.isdigit() else None,
        ))
    return stats


def container_stats(node: Node) -> List[ContainerStats]:
    with ex.get_executor(node) as executor:
        out = _require_ok(
            executor.run("docker stats --no-stream --format '{{json .}}'", timeout=30), "docker stats"
        )
    return parse_container_stats(out)


_SIZE_UNITS = {"b": 1, "kb": 1e3, "mb": 1e6, "gb": 1e9, "tb": 1e12,
               "kib": 1024, "mib": 1024 ** 2, "gib": 1024 ** 3, "tib": 1024 ** 4}


def parse_size(text: str) -> Optional[float]:
    """Bytes in a docker size such as '12.5MiB' or '1.2kB'."""
    match = re.match(r"^\s*([\d.]+)\s*([a-zA-Z]+)?\s*$", text or "")
    if not match:
        return None
    unit = _SIZE_UNITS.get((match.group(2) or "b").lower())
    value = _to_float(match.group(1))
    return value * unit if unit is not None and value is not None else None


def split_io(text: str) -> tuple[Optional[float], Optional[float]]:
    """('1.2kB / 3MB') -> (1200.0, 3000000.0)"""
    parts = (text or "").split("/")
    if len(parts) != 2:
        return None, None
    return parse_size(parts[0]), parse_size(parts[1])


def list_images(node: Node) -> List[Dict[str, str]]:
    with ex.get_executor(node) as executor:
        out = _require_ok(executor.run("docker images --format '{{json .}}'"), "docker images")
    return [
        {
            "repository": str(r.get("Repository", "")),
            "tag": str(r.get("Tag", "")),
            "id": str(r.get("ID", "")),
            "size": str(r.get("Size", "")),
            "created": str(r.get("CreatedSince", "")),
        }
        for r in _parse_json_lines(out)
    ]

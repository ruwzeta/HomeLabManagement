#!/usr/bin/env python3
"""
HomeOrch host agent.

Runs natively on the machine (Windows, Linux or macOS) so HomeOrch - which lives in a
container and can't see host processes - can list and manage the dev servers you run
there: anything listening on a TCP port, grouped by the process tree that owns it.

  GET    /health
  GET    /servers?all=1             listening servers (dev servers only unless all=1)
  POST   /servers/<pid>/stop        stop the whole process tree that owns the port
  POST   /servers/<pid>/restart     stop it and relaunch the same command in the same folder
  GET    /servers/<pid>/logs        output of servers this agent launched
  GET    /profiles                  saved dev servers (name, folder, command)
  POST   /profiles                  create            PUT /profiles/<id>   update
  DELETE /profiles/<id>             delete            POST /profiles/<id>/start | /stop
  GET    /profiles/<id>/logs
  GET    /gpu                       NVIDIA GPU load, memory and temperature (nvidia-smi)

Every request except /health needs "Authorization: Bearer <HOMEORCH_API_TOKEN>".
Binds to 127.0.0.1 by default; Docker Desktop containers reach it at host.docker.internal.
Only dependency: psutil.
"""

from __future__ import annotations

import ipaddress
import json
import os
import platform
import re
import secrets
import shlex
import shutil
import socket
import subprocess
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qs, urlparse

import psutil

VERSION = "1.2.0"
AGENT_DIR = Path(__file__).resolve().parent
STATE_PATH = Path(os.environ.get("HOMEORCH_AGENT_STATE", AGENT_DIR / "state.json"))
LOG_DIR = Path(os.environ.get("HOMEORCH_AGENT_LOGS", AGENT_DIR / "logs"))
IS_WINDOWS = os.name == "nt"
SELF_PID = os.getpid()

# --------------------------------------------------------------------------------------
# Classification
# --------------------------------------------------------------------------------------

def _base(name: str) -> str:
    name = (name or "").lower()
    return name[:-4] if name.endswith(".exe") else name


# Runtimes / tools that dev servers run under.
DEV_RUNTIMES = {
    "node", "nodejs", "deno", "bun", "python", "python3", "pythonw", "py", "uvicorn", "gunicorn",
    "hypercorn", "flask", "streamlit", "jupyter", "jupyter-lab", "ruby", "rails", "puma", "php",
    "java", "dotnet", "go", "air", "hugo", "jekyll", "caddy", "esbuild", "wrangler", "workerd",
    "cargo", "trunk", "zola", "mkdocs", "ollama",
}
# Package managers / wrappers that sit between your terminal and the real server process.
LAUNCHERS = {
    "node", "nodejs", "npm", "npx", "pnpm", "yarn", "bun", "bunx", "deno", "python", "python3",
    "pythonw", "py", "uv", "uvx", "poetry", "pipenv", "hatch", "pdm", "rye", "cargo", "go",
    "dotnet", "mvn", "gradle", "java", "nodemon", "turbo", "nx", "concurrently", "watchexec",
}
SHELLS = {"cmd", "sh", "bash", "zsh", "dash", "fish", "powershell", "pwsh"}
DOCKER_PROCS = {"com.docker.backend", "com.docker.proxy", "vpnkit", "docker-proxy",
                "dockerd", "com.docker.vpnkit", "vpnkit-bridge", "docker desktop"}
SYSTEM_PROCS = {
    "system", "system idle process", "svchost", "lsass", "wininit", "services", "spoolsv",
    "smss", "csrss", "winlogon", "searchindexer", "msmpeng", "lsm", "mdnsresponder", "systemd",
    "systemd-resolved", "sshd", "cupsd", "rpcbind", "avahi-daemon", "launchd", "rapportd",
    "controlcenter", "sharingd", "nvcontainer", "nvidia web helper",
}

FRAMEWORKS = [
    (r"\bollama\b", "Ollama"),
    (r"\bnext(\.js)?\b.*\b(dev|start)\b|next-server|next[\\/]dist", "Next.js"),
    (r"\bnuxt|nuxi\b", "Nuxt"),
    (r"\bastro\b", "Astro"),
    (r"\bremix\b", "Remix"),
    (r"svelte-?kit", "SvelteKit"),
    (r"\bstorybook\b", "Storybook"),
    (r"\bexpo\b", "Expo"),
    (r"\bgatsby\b", "Gatsby"),
    (r"docusaurus", "Docusaurus"),
    (r"react-scripts", "Create React App"),
    (r"@angular|\bng(\.js)?\b.*\bserve\b", "Angular"),
    (r"webpack(-dev-server| serve)", "webpack"),
    (r"\bparcel\b", "Parcel"),
    (r"\bvite\b", "Vite"),
    (r"wrangler|workerd", "Wrangler"),
    (r"\buvicorn\b", "Uvicorn"),
    (r"\bfastapi\b", "FastAPI"),
    (r"\bgunicorn\b", "Gunicorn"),
    (r"\bhypercorn\b", "Hypercorn"),
    (r"manage\.py.*runserver", "Django"),
    (r"\bflask\b", "Flask"),
    (r"\bstreamlit\b", "Streamlit"),
    (r"\bgradio\b", "Gradio"),
    (r"jupyter|ipykernel", "Jupyter"),
    (r"http\.server", "Python http.server"),
    (r"\bmkdocs\b", "MkDocs"),
    (r"\brails\b|\bpuma\b", "Rails"),
    (r"\bhugo\b", "Hugo"),
    (r"\bjekyll\b", "Jekyll"),
    (r"live-server|http-server|\bnpx\s+serve\b|[\\/]serve[\\/]", "Static server"),
    (r"nodemon", "nodemon"),
    (r"\b(tsx|ts-node)\b", "Node (TS)"),
    (r"dotnet.*\b(watch|run)\b", ".NET"),
    (r"spring-boot|\bbootrun\b", "Spring Boot"),
]

LOOPBACK = {"127.0.0.1", "::1", "localhost"}


def _trusted_host_name(name: str) -> bool:
    """IP addresses and names a DNS-rebinding attacker can't control."""
    if not name:
        return False
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        pass
    return name in LOOPBACK or "." not in name or name.endswith((".internal", ".local", ".lan", ".localhost"))


def detect_framework(cmd: str, name: str) -> str:
    low = cmd.lower()
    for pattern, label in FRAMEWORKS:
        if re.search(pattern, low):
            return label
    base = _base(name)
    if base == "wslrelay":
        return "WSL (forwarded port)"
    return {"node": "Node.js", "python": "Python", "python3": "Python", "pythonw": "Python",
            "deno": "Deno", "bun": "Bun", "java": "Java", "dotnet": ".NET", "php": "PHP",
            "ruby": "Ruby", "go": "Go"}.get(base, name or "unknown")


def cmd_str(args: List[str]) -> str:
    return subprocess.list2cmdline(args) if IS_WINDOWS else shlex.join(args)


def _cmdline(proc: psutil.Process) -> Optional[List[str]]:
    """Command line without the empty padding left when a process retitles itself (npm on Linux)."""
    cmd = _safe(proc.cmdline, None)
    if cmd is None:
        return None
    cmd = [c for c in cmd if c != ""]
    if len(cmd) == 1 and " " in cmd[0] and not os.path.exists(cmd[0]) and not IS_WINDOWS:
        cmd = shlex.split(cmd[0])
    return cmd


def _framework(listener_cmd: str, root_cmd: str, listener_name: str) -> str:
    """The listening process says the most; fall back to the launcher (npm run dev -> vite...)."""
    generic = detect_framework("", listener_name)
    found = detect_framework(listener_cmd, listener_name)
    if found != generic:
        return found
    via_root = detect_framework(root_cmd, listener_name)
    return via_root


def _safe(fn, default=None):
    try:
        return fn()
    except (psutil.Error, OSError, ValueError):
        return default


def _names(proc: psutil.Process) -> set:
    """Every name a process goes by: npm retitles itself 'npm run dev', node.exe hosts npm-cli.js..."""
    names = set()
    raw = _safe(proc.name, "") or ""
    names.add(_base(raw))
    names.add(_base(raw.split(" ")[0]))
    cmd = _safe(proc.cmdline, []) or []
    for part in cmd[:2]:
        leaf = re.split(r"[\\/]", part)[-1]
        names.add(_base(leaf))
        if leaf.endswith(("-cli.js", "-cli.cjs")):
            names.add(leaf.split("-cli")[0])          # npm-cli.js -> npm, pnpm-cli -> pnpm
    exe = _safe(proc.exe, "") or ""
    if exe:
        names.add(_base(re.split(r"[\\/]", exe)[-1]))
    names.discard("")
    return names


def _is_launcher(proc: psutil.Process) -> bool:
    """A parent that only exists to run the server (npm, `cmd /c`, `sh -c`, uv run...)."""
    names = _names(proc)
    if names & LAUNCHERS:
        return True
    if names & SHELLS:
        args = [a.lower() for a in (_safe(proc.cmdline, []) or [])[1:]]
        if any(a in ("/k", "-noexit", "-i", "--login", "-l") for a in args):
            return False  # an interactive terminal: never stop the user's shell
        return any(a in ("/c", "-c", "-command", "-file") for a in args)
    return False


def find_root(proc: psutil.Process, stop_pids: set) -> psutil.Process:
    """Walk up through launchers so 'stop' takes down `npm run dev`, not just its child."""
    root = proc
    for _ in range(8):
        parent = _safe(root.parent)
        if parent is None or parent.pid in stop_pids or parent.pid in (0, 1, 4):
            break
        if not _is_launcher(parent):
            break
        root = parent
    return root


def classify(name: str, cmd: str, accessible: bool) -> str:
    base = _base(name)
    if base == "wslrelay":
        return "wsl"  # a port forwarded from a WSL distro (often a dev server running in WSL)
    if base in DOCKER_PROCS or base.startswith("com.docker"):
        return "docker"
    if not accessible or base in SYSTEM_PROCS:
        return "system"
    if base in DEV_RUNTIMES:
        return "dev"
    if detect_framework(cmd, "") not in ("", "unknown"):
        return "dev"
    return "other"


# --------------------------------------------------------------------------------------
# State (saved profiles + processes this agent launched)
# --------------------------------------------------------------------------------------

class State:
    def __init__(self, path: Path):
        self.path = path
        self.lock = threading.RLock()
        self.profiles: List[Dict[str, Any]] = []
        self.runs: Dict[str, Dict[str, Any]] = {}  # str(pid) -> run info
        self.load()

    def load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        self.profiles = data.get("profiles", [])
        self.runs = {}
        for pid, run in (data.get("runs") or {}).items():
            if _run_alive(int(pid), run):
                self.runs[pid] = run

    def save(self) -> None:
        with self.lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"profiles": self.profiles, "runs": self.runs}, indent=2), encoding="utf-8")
            os.replace(tmp, self.path)

    def prune(self) -> None:
        with self.lock:
            dead = [pid for pid, run in self.runs.items() if not _run_alive(int(pid), run)]
            for pid in dead:
                self.runs.pop(pid, None)
            if dead:
                self.save()

    def profile(self, profile_id: str) -> Optional[Dict[str, Any]]:
        return next((p for p in self.profiles if p["id"] == profile_id), None)

    def run_for_profile(self, profile_id: str) -> Optional[tuple]:
        self.prune()
        for pid, run in self.runs.items():
            if run.get("profile_id") == profile_id:
                return int(pid), run
        return None


def _run_alive(pid: int, run: Dict[str, Any]) -> bool:
    proc = _safe(lambda: psutil.Process(pid))
    if proc is None:
        return False
    created = _safe(proc.create_time)
    # Guard against PID reuse.
    return created is not None and abs(created - run.get("create_time", created)) < 2 and \
        _safe(proc.status) != psutil.STATUS_ZOMBIE


# --------------------------------------------------------------------------------------
# Process control
# --------------------------------------------------------------------------------------

def kill_tree(pid: int, timeout: float = 5.0) -> List[int]:
    root = _safe(lambda: psutil.Process(pid))
    if root is None:
        raise LookupError(f"Process {pid} is not running")
    if root.pid == SELF_PID:
        raise PermissionError("Refusing to stop the HomeOrch agent itself")
    names = _names(root)
    if names & DOCKER_PROCS or any(n.startswith("com.docker") for n in names) or names & SYSTEM_PROCS \
            or "wslrelay" in names:
        raise PermissionError(f"Refusing to stop {root.name()}: it's part of Docker, WSL or the OS")
    if names & SHELLS and not _is_launcher(root):
        raise PermissionError("Refusing to stop an interactive terminal")
    procs = (_safe(lambda: root.children(recursive=True), []) or []) + [root]
    for p in procs:
        _safe(p.terminate)
    _, alive = psutil.wait_procs(procs, timeout=timeout)
    for p in alive:
        _safe(p.kill)
    psutil.wait_procs(alive, timeout=2)
    return [p.pid for p in procs]


def launch(command: Any, cwd: str, log_path: Path, env_extra: Optional[Dict[str, str]] = None) -> psutil.Process:
    """Start a command detached from the agent, logging stdout+stderr to log_path."""
    if not cwd or not Path(cwd).is_dir():
        raise ValueError(f"Folder does not exist: {cwd}")
    log_path.parent.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env.pop("HOMEORCH_API_TOKEN", None)
    env.setdefault("BROWSER", "none")          # stop CRA / Vite from popping a browser tab
    env.setdefault("PYTHONUNBUFFERED", "1")
    env.update(env_extra or {})

    log = open(log_path, "ab", buffering=0)
    shown = command if isinstance(command, str) else cmd_str(command)
    log.write(f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')} starting in {cwd}\n===== {shown}\n".encode())
    kwargs: Dict[str, Any] = dict(cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
    if IS_WINDOWS:
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
    else:
        kwargs["start_new_session"] = True

    if isinstance(command, list):
        popen = subprocess.Popen(command, **kwargs)
    elif IS_WINDOWS:
        popen = subprocess.Popen(f'cmd.exe /d /s /c "{command}"', **kwargs)
    else:
        popen = subprocess.Popen(["/bin/sh", "-c", command], **kwargs)
    log.close()
    return psutil.Process(popen.pid)


def tail_file(path: Path, lines: int) -> str:
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - max(4096, lines * 400)))
            data = f.read().decode("utf-8", errors="replace")
    except OSError:
        return ""
    return "\n".join(data.splitlines()[-lines:])


# --------------------------------------------------------------------------------------
# Discovery
# --------------------------------------------------------------------------------------

_cpu_cache: Dict[int, psutil.Process] = {}


def _cpu(pid: int) -> float:
    proc = _cpu_cache.get(pid)
    if proc is None or not _safe(proc.is_running, False):
        proc = _safe(lambda: psutil.Process(pid))
        if proc is None:
            return 0.0
        _cpu_cache[pid] = proc
        _safe(lambda: proc.cpu_percent(None))
        return 0.0
    return round(_safe(lambda: proc.cpu_percent(None), 0.0) or 0.0, 1)


def list_servers(state: State, include_all: bool, agent_port: int) -> List[Dict[str, Any]]:
    state.prune()
    listeners: Dict[int, Dict[int, set]] = {}
    for conn in _safe(lambda: psutil.net_connections(kind="tcp"), []) or []:
        if conn.status != psutil.CONN_LISTEN or not conn.pid or not conn.laddr:
            continue
        if conn.pid == SELF_PID:
            continue
        listeners.setdefault(conn.pid, {}).setdefault(conn.laddr.port, set()).add(conn.laddr.ip)

    managed_by_pid: Dict[int, Dict[str, Any]] = {int(pid): run for pid, run in state.runs.items()}
    stop_pids = {SELF_PID}
    groups: Dict[int, Dict[str, Any]] = {}
    for pid, ports in listeners.items():
        proc = _safe(lambda: psutil.Process(pid))
        if proc is None:
            continue
        root = find_root(proc, stop_pids)
        # A process started by this agent is the root of its own tree.
        anc = proc
        for _ in range(8):
            if anc.pid in managed_by_pid:
                root = anc
                break
            anc = _safe(anc.parent)
            if anc is None:
                break
        g = groups.setdefault(root.pid, {"root": root, "listener_pids": set(), "ports": {}})
        g["listener_pids"].add(pid)
        for port, ips in ports.items():
            g["ports"].setdefault(port, set()).update(ips)

    out = []
    for root_pid, g in groups.items():
        root: psutil.Process = g["root"]
        listener = _safe(lambda: psutil.Process(min(g["listener_pids"])))
        lname = _safe(listener.name, "") if listener else ""
        lcmd_list = _cmdline(listener) if listener else None
        root_cmd_list = _cmdline(root)
        accessible = lcmd_list is not None
        lcmd = " ".join(lcmd_list or [])
        root_cmd = " ".join(root_cmd_list or [])
        kind = classify(lname, f"{lcmd} {root_cmd}", accessible)
        if not include_all and kind not in ("dev", "wsl"):
            continue
        tree = [root] + (_safe(lambda: root.children(recursive=True), []) or [])
        mem = sum((_safe(lambda p=p: p.memory_info().rss, 0) or 0) for p in tree)
        cpu = sum(_cpu(p.pid) for p in tree)
        created = _safe(root.create_time, None)
        cwd = _safe(root.cwd, None) or (_safe(listener.cwd, None) if listener else None)
        ports = sorted(g["ports"])
        run = managed_by_pid.get(root_pid)
        out.append({
            "pid": root_pid,
            "listener_pids": sorted(g["listener_pids"]),
            "name": _safe(root.name, "") or lname,
            "process": lname,
            "framework": _framework(lcmd, root_cmd, lname),
            "kind": kind,
            "ports": [{"port": p, "addresses": sorted(g["ports"][p]),
                       "local_only": all(ip in LOOPBACK for ip in g["ports"][p])} for p in ports],
            "command": cmd_str(root_cmd_list) if root_cmd_list else "",
            "listener_command": lcmd,
            "cwd": cwd,
            "project": Path(cwd).name if cwd else None,
            "user": _safe(root.username, None),
            "started_at": created,
            "uptime_seconds": round(time.time() - created) if created else None,
            "cpu_percent": round(cpu, 1),
            "memory_mb": round(mem / 1048576, 1),
            "managed": bool(run),
            "profile_id": run.get("profile_id") if run else None,
            "has_logs": bool(run),
            "restartable": bool(root_cmd_list and cwd and kind in ("dev", "other")),
            "stoppable": kind in ("dev", "other"),
        })
    kind_order = {"dev": 0, "wsl": 1, "other": 2, "docker": 3, "system": 4}
    out.sort(key=lambda s: (kind_order.get(s["kind"], 9), s["ports"][0]["port"] if s["ports"] else 0))
    return out


# --------------------------------------------------------------------------------------
# GPU
# --------------------------------------------------------------------------------------

GPU_FIELDS = ("index", "name", "utilization.gpu", "memory.used", "memory.total", "temperature.gpu", "power.draw")


def find_nvidia_smi() -> Optional[str]:
    found = shutil.which("nvidia-smi")
    if found or not IS_WINDOWS:
        return found
    for root, tail in ((os.environ.get("SystemRoot"), r"System32\nvidia-smi.exe"),
                       (os.environ.get("ProgramFiles"), r"NVIDIA Corporation\NVSMI\nvidia-smi.exe")):
        if root and (Path(root) / tail).is_file():
            return str(Path(root) / tail)
    return None


def _number(text: str) -> Optional[float]:
    try:
        return float(text)
    except ValueError:
        return None  # "[N/A]" and friends


def parse_gpus(output: str) -> List[Dict[str, Any]]:
    gpus = []
    for line in output.splitlines():
        cols = [c.strip() for c in line.split(",")]
        if len(cols) != len(GPU_FIELDS) or not cols[0].isdigit():
            continue
        gpus.append({"index": int(cols[0]), "name": cols[1], "utilization_percent": _number(cols[2]),
                     "memory_used_mb": _number(cols[3]), "memory_total_mb": _number(cols[4]),
                     "temperature_c": _number(cols[5]), "power_w": _number(cols[6])})
    return gpus


def keep_awake() -> Dict[str, Any]:
    """Restarts Windows' countdown to sleep. HomeOrch calls this every half minute while GPU jobs wait or run."""
    if not IS_WINDOWS:
        return {"supported": False}
    import ctypes
    ES_SYSTEM_REQUIRED = 0x00000001  # the system only; the screen may still turn off
    return {"supported": bool(ctypes.windll.kernel32.SetThreadExecutionState(ES_SYSTEM_REQUIRED))}


def read_gpus() -> Dict[str, Any]:
    exe = find_nvidia_smi()
    if not exe:
        return {"gpus": [], "error": "nvidia-smi was not found on this machine. Is the NVIDIA driver installed?"}
    # The agent runs without a console, so Windows would otherwise flash one on every reading.
    flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if IS_WINDOWS else {}
    try:
        res = subprocess.run([exe, f"--query-gpu={','.join(GPU_FIELDS)}", "--format=csv,noheader,nounits"],
                             stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=10, **flags)
    except (OSError, subprocess.TimeoutExpired) as e:
        return {"gpus": [], "error": f"nvidia-smi failed: {e}"}
    gpus = parse_gpus(res.stdout)
    if gpus:
        return {"gpus": gpus, "error": None}
    return {"gpus": [], "error": (res.stderr or res.stdout).strip()[:300] or "nvidia-smi listed no GPUs"}


# --------------------------------------------------------------------------------------
# HTTP API
# --------------------------------------------------------------------------------------

class ApiError(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status = status
        self.detail = detail


def _profile_status(state: State, profile: Dict[str, Any], listening: Dict[int, bool]) -> Dict[str, Any]:
    found = state.run_for_profile(profile["id"])
    port = profile.get("port")
    port_busy = bool(port and listening.get(int(port)))
    return {**profile, "running": bool(found) or port_busy, "pid": found[0] if found else None,
            "managed": bool(found), "port_in_use": port_busy}


def _listening_ports() -> Dict[int, bool]:
    ports: Dict[int, bool] = {}
    for c in _safe(lambda: psutil.net_connections(kind="tcp"), []) or []:
        if c.status == psutil.CONN_LISTEN and c.laddr:
            ports[c.laddr.port] = True
    return ports


def _clean_profile(body: Dict[str, Any], existing: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    name = str(body.get("name") or "").strip()
    cwd = str(body.get("cwd") or "").strip().strip('"')
    command = str(body.get("command") or "").strip()
    if not name or not cwd or not command:
        raise ApiError(400, "name, cwd (folder) and command are required")
    port = body.get("port")
    if port in ("", None):
        port = None
    else:
        try:
            port = int(port)
            assert 0 < port < 65536
        except (ValueError, AssertionError, TypeError):
            raise ApiError(400, "port must be a number between 1 and 65535")
    env = body.get("env") or {}
    if not isinstance(env, dict):
        raise ApiError(400, "env must be an object")
    return {
        "id": existing["id"] if existing else uuid.uuid4().hex[:10],
        "name": name, "cwd": cwd, "command": command, "port": port,
        "env": {str(k): str(v) for k, v in env.items()},
        "created_at": existing.get("created_at") if existing else time.time(),
    }


class Handler(BaseHTTPRequestHandler):
    server_version = f"HomeOrchAgent/{VERSION}"
    state: State
    token: str
    agent_port: int

    def log_message(self, fmt, *args):  # quieter default logging
        sys.stderr.write("%s %s\n" % (self.log_date_time_string(), fmt % args))

    # --- plumbing ---
    def _send(self, status: int, payload: Any, content_type: str = "application/json") -> None:
        body = payload if isinstance(payload, (bytes, bytearray)) else json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body(self) -> Dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        if not length:
            return {}
        try:
            data = json.loads(self.rfile.read(length))
        except ValueError:
            raise ApiError(400, "Invalid JSON body")
        if not isinstance(data, dict):
            raise ApiError(400, "Body must be a JSON object")
        return data

    def _authorized(self) -> bool:
        if not self.token:
            return True
        auth = self.headers.get("Authorization", "")
        given = auth[7:] if auth.lower().startswith("bearer ") else ""
        return secrets.compare_digest(given.encode(), self.token.encode())

    def _from_browser(self) -> bool:
        """HomeOrch calls the agent server-to-server and never sends these. A browser always
        does, so a web page (including one using DNS rebinding) can't reach the agent."""
        if self.headers.get("Origin") is not None or self.headers.get("Sec-Fetch-Site") is not None:
            return True
        host = (self.headers.get("Host") or "").strip().lower()
        name = host[1:].split("]", 1)[0] if host.startswith("[") else host.rsplit(":", 1)[0]
        return not _trusted_host_name(name)

    def _dispatch(self, method: str) -> None:
        url = urlparse(self.path)
        parts = [p for p in url.path.split("/") if p]
        query = {k: v[-1] for k, v in parse_qs(url.query).items()}
        try:
            if self._from_browser():
                raise ApiError(403, "The host agent only accepts requests from HomeOrch, not from a browser")
            if parts == ["health"] and method == "GET":
                return self._send(200, {"status": "ok", "version": VERSION, "hostname": socket.gethostname(),
                                        "platform": platform.system(), "platform_release": platform.release(),
                                        "pid": SELF_PID, "auth_required": bool(self.token)})
            if not self._authorized():
                raise ApiError(401, "Missing or invalid token")
            result = self.route(method, parts, query)
            if isinstance(result, tuple):
                self._send(200, result[0].encode(), result[1])
            else:
                self._send(200, result)
        except ApiError as e:
            self._send(e.status, {"detail": e.detail})
        except LookupError as e:
            self._send(404, {"detail": str(e)})
        except PermissionError as e:
            self._send(403, {"detail": str(e) or "Permission denied"})
        except psutil.AccessDenied:
            self._send(403, {"detail": "Access denied - this process belongs to another user or the system"})
        except (ValueError, OSError) as e:
            self._send(400, {"detail": str(e)})
        except Exception as e:  # pragma: no cover - last resort
            self._send(500, {"detail": f"{type(e).__name__}: {e}"})

    def do_GET(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")

    def do_PUT(self):
        self._dispatch("PUT")

    def do_DELETE(self):
        self._dispatch("DELETE")

    # --- routes ---
    def route(self, method: str, parts: List[str], query: Dict[str, str]):
        st = self.state
        if parts == ["gpu"] and method == "GET":
            return read_gpus()

        if parts == ["awake"] and method == "POST":
            return keep_awake()

        if parts == ["servers"] and method == "GET":
            include_all = query.get("all", "0").lower() in ("1", "true", "yes")
            return {"servers": list_servers(st, include_all, self.agent_port), "hostname": socket.gethostname()}

        if len(parts) == 3 and parts[0] == "servers":
            pid = _int(parts[1])
            action = parts[2]
            if action == "stop" and method == "POST":
                killed = kill_tree(pid)
                with st.lock:
                    st.runs.pop(str(pid), None)
                    st.save()
                return {"message": f"Stopped process tree {pid}", "pids": killed}
            if action == "restart" and method == "POST":
                return self._restart(pid)
            if action == "logs" and method == "GET":
                run = st.runs.get(str(pid))
                if not run:
                    raise ApiError(404, "Logs are only available for servers started or restarted from HomeOrch")
                return (tail_file(Path(run["log"]), _int(query.get("tail", "300"))), "text/plain; charset=utf-8")

        if parts == ["profiles"]:
            if method == "GET":
                listening = _listening_ports()
                return [_profile_status(st, p, listening) for p in st.profiles]
            if method == "POST":
                prof = _clean_profile(self._body())
                with st.lock:
                    st.profiles.append(prof)
                    st.save()
                return prof

        if len(parts) >= 2 and parts[0] == "profiles":
            prof = st.profile(parts[1])
            if prof is None:
                raise ApiError(404, "Saved server not found")
            if len(parts) == 2:
                if method == "PUT":
                    updated = _clean_profile(self._body(), prof)
                    with st.lock:
                        st.profiles = [updated if p["id"] == prof["id"] else p for p in st.profiles]
                        st.save()
                    return updated
                if method == "DELETE":
                    with st.lock:
                        st.profiles = [p for p in st.profiles if p["id"] != prof["id"]]
                        st.save()
                    return {"message": f"Deleted {prof['name']}"}
            if len(parts) == 3:
                action = parts[2]
                if action == "start" and method == "POST":
                    if st.run_for_profile(prof["id"]):
                        raise ApiError(409, f"{prof['name']} is already running")
                    if prof.get("port") and _listening_ports().get(int(prof["port"])):
                        raise ApiError(409, f"Port {prof['port']} is already in use - stop that server first")
                    proc = launch(prof["command"], prof["cwd"], LOG_DIR / f"profile-{prof['id']}.log", prof.get("env"))
                    self._register(proc, prof["command"], prof["cwd"], LOG_DIR / f"profile-{prof['id']}.log", prof["id"])
                    return {"message": f"Started {prof['name']}", "pid": proc.pid}
                if action == "stop" and method == "POST":
                    found = st.run_for_profile(prof["id"])
                    if not found:
                        raise ApiError(409, f"{prof['name']} wasn't started from HomeOrch, so stop it from the running list")
                    killed = kill_tree(found[0])
                    with st.lock:
                        st.runs.pop(str(found[0]), None)
                        st.save()
                    return {"message": f"Stopped {prof['name']}", "pids": killed}
                if action == "logs" and method == "GET":
                    return (tail_file(LOG_DIR / f"profile-{prof['id']}.log", _int(query.get("tail", "300"))),
                            "text/plain; charset=utf-8")
        raise ApiError(404, "Not found")

    def _register(self, proc: psutil.Process, command: Any, cwd: str, log: Path, profile_id: Optional[str]):
        with self.state.lock:
            self.state.runs[str(proc.pid)] = {
                "command": command if isinstance(command, str) else cmd_str(command),
                "cwd": cwd, "log": str(log), "profile_id": profile_id,
                "create_time": _safe(proc.create_time, time.time()), "started_at": time.time(),
            }
            self.state.save()

    def _restart(self, pid: int):
        st = self.state
        run = st.runs.get(str(pid))
        proc = _safe(lambda: psutil.Process(pid))
        if proc is None:
            raise LookupError(f"Process {pid} is not running")
        if run:
            command: Any = run["command"]
            cwd = run["cwd"]
            profile_id = run.get("profile_id")
            log = Path(run["log"])
            if profile_id and st.profile(profile_id):
                prof = st.profile(profile_id)
                command, cwd = prof["command"], prof["cwd"]
        else:
            command = _cmdline(proc) or []
            cwd = proc.cwd()
            profile_id = None
            log = LOG_DIR / f"adhoc-{Path(cwd).name or 'server'}-{uuid.uuid4().hex[:6]}.log"
            if not command:
                raise ApiError(400, "Can't read this process's command line")
        kill_tree(pid)
        with st.lock:
            st.runs.pop(str(pid), None)
        time.sleep(0.5)  # let the port free up
        env = st.profile(profile_id).get("env") if profile_id and st.profile(profile_id) else None
        new = launch(command, cwd, log, env)
        self._register(new, command, cwd, log, profile_id)
        return {"message": f"Restarted (new PID {new.pid})", "pid": new.pid}


def _int(value: str) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        raise ApiError(400, f"Expected a number, got {value!r}")


def _read_env_file(path: Path) -> Dict[str, str]:
    values: Dict[str, str] = {}
    try:
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            m = re.match(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$", line)
            if m:
                values[m.group(1)] = m.group(2).strip('"').strip("'")
    except OSError:
        pass
    return values


def make_server(host: str, port: int, token: str, state: Optional[State] = None) -> ThreadingHTTPServer:
    handler = type("BoundHandler", (Handler,), {"state": state or State(STATE_PATH), "token": token,
                                                 "agent_port": port})
    return ThreadingHTTPServer((host, port), handler)


def main() -> None:
    if sys.stdout is None or sys.stderr is None:
        # Started with pythonw.exe (no console): keep a log file instead.
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        sys.stdout = sys.stderr = open(LOG_DIR / "agent.log", "a", buffering=1, encoding="utf-8")
    env_file = _read_env_file(AGENT_DIR.parent / ".env")
    token = os.environ.get("HOMEORCH_API_TOKEN") or env_file.get("HOMEORCH_API_TOKEN", "")
    host = os.environ.get("HOMEORCH_AGENT_BIND") or env_file.get("HOMEORCH_AGENT_BIND") or "127.0.0.1"
    port = int(os.environ.get("HOMEORCH_AGENT_PORT") or env_file.get("HOMEORCH_AGENT_PORT") or 8765)
    if not token and host not in LOOPBACK:
        sys.exit("Refusing to listen on a non-loopback address without HOMEORCH_API_TOKEN set.")
    server = make_server(host, port, token)
    (AGENT_DIR / "agent.pid").write_text(str(SELF_PID))
    print(f"HomeOrch host agent {VERSION} listening on http://{host}:{port} (auth {'on' if token else 'OFF'})",
          flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        try:
            (AGENT_DIR / "agent.pid").unlink()
        except OSError:
            pass


if __name__ == "__main__":
    main()

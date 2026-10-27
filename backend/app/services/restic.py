"""
Backups with restic, run in a throwaway ``restic/restic`` container on the node that holds
the data, so nodes need nothing installed but Docker.

Inside the container:

- host folders are mounted read-only under ``/hostfs`` (``/srv/data`` -> ``/hostfs/srv/data``),
- Docker volumes under ``/volumes/<name>``,
- HomeOrch's own database (a consistent copy staged on the node) under ``/homeorch``.

Snapshot paths keep these prefixes, which is how an in-place restore puts files back where
they came from. The repository location and password go in an env file (mode 600) under the
node's deploy dir, never on a command line.

A repository in a folder on a node is reached over SFTP as that node's SSH user (also from
the node itself, so the repository has one owner), with a key HomeOrch generates once. Its
public key is added to that node's ``authorized_keys`` with ``restrict`` (no forwarding, no
PTY), and the private key is copied to the nodes that use the repository. Only a repository
on the machine running HomeOrch is mounted directly.

Everything here is blocking; ``backup_service`` runs it in worker threads.
"""
import json
import logging
import shlex
import threading
from dataclasses import dataclass, field
from typing import Callable, Dict, Iterator, List, Optional

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from app.config import settings
from app.models import BackupJob, BackupRetention, BackupSnapshot, BackupStats, BackupTarget, Node
from app.services import executor as ex
from app.services.executor import parse_exit_marker

logger = logging.getLogger(__name__)

HOSTFS = "/hostfs"
VOLUMES = "/volumes"
HOMEORCH = "/homeorch"
SSH_DIR_IN_CONTAINER = "/homeorch-ssh"
# restic's exit code when `cat config` finds no repository (restic 0.17+).
EXIT_NO_REPOSITORY = 10
# restic backup: the snapshot was made, but some files couldn't be read.
EXIT_INCOMPLETE = 3


class BackupError(Exception):
    pass


# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

def host_path(node: Node, path: str) -> str:
    """Absolute path on the node; ./relative paths live under its deploy dir."""
    if path.startswith("./"):
        return f"{node.deploy_dir.rstrip('/')}/{path[2:]}"
    return path.rstrip("/") or "/"


def backups_dir(node: Node) -> str:
    return f"{node.deploy_dir.rstrip('/')}/backups"


def private_dir(node: Node) -> str:
    """Env files, the SFTP key and the staged database: readable by the SSH user only."""
    return f"{backups_dir(node)}/.homeorch"


def default_restore_dir(node: Node, snapshot_short_id: str, stamp: str) -> str:
    return f"{backups_dir(node)}/restore/{snapshot_short_id}-{stamp}"


def container_path(kind: str, value: str, node: Node) -> str:
    if kind == "path":
        return HOSTFS + host_path(node, value)
    if kind == "volume":
        return f"{VOLUMES}/{value}"
    return HOMEORCH


def host_exclude(pattern: str) -> str:
    """Absolute exclude patterns are host paths; they live under /hostfs in the container."""
    return HOSTFS + pattern if pattern.startswith("/") else pattern


def strip_prefix(path: str) -> str:
    """How a snapshot path reads on the host: /hostfs/srv/x -> /srv/x, /volumes/db -> volume db."""
    if path == HOSTFS or path.startswith(HOSTFS + "/"):
        return path[len(HOSTFS):] or "/"
    if path.startswith(VOLUMES + "/"):
        return f"volume {path[len(VOLUMES) + 1:]}"
    if path == HOMEORCH:
        return "HomeOrch database"
    return path


# ---------------------------------------------------------------------------
# SFTP key
# ---------------------------------------------------------------------------

def generate_ssh_key() -> Dict[str, str]:
    key = Ed25519PrivateKey.generate()
    private = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.OpenSSH,
                                serialization.NoEncryption()).decode()
    public = key.public_key().public_bytes(serialization.Encoding.OpenSSH,
                                           serialization.PublicFormat.OpenSSH).decode()
    return {"private": private, "public": f"{public} homeorch-backup"}


def authorized_keys_line(public_key: str) -> str:
    # restrict: no port / agent / X11 forwarding and no PTY. SFTP still works.
    return f"restrict {public_key}"


# ---------------------------------------------------------------------------
# Repository access
# ---------------------------------------------------------------------------

@dataclass
class Repo:
    env: Dict[str, str]
    mounts: List[str] = field(default_factory=list)
    options: List[str] = field(default_factory=list)  # restic -o key=value
    sftp_target: Optional[Node] = None  # the node to authorise the SFTP key on


def needs_ssh_key(target: BackupTarget, target_node: Optional[Node]) -> bool:
    return target.kind == "node" and target_node is not None and target_node.connection_type == "ssh"


def reachability_error(target: BackupTarget, run_node: Node, target_node: Optional[Node]) -> Optional[str]:
    """Why ``run_node`` can't use this repository, or None."""
    if target.kind != "node":
        return None
    if target_node is None:
        return "The node holding this repository no longer exists."
    if target_node.id == run_node.id:
        return None
    if target_node.connection_type != "ssh":
        return (f"The repository is on {target_node.name}, the machine running HomeOrch, which other nodes "
                "can't reach over SSH. Put it on another node, or back up from that machine only.")
    return None


def repository(target: BackupTarget, run_node: Node, target_node: Optional[Node]) -> Repo:
    error = reachability_error(target, run_node, target_node)
    if error:
        raise BackupError(error)
    env = {"RESTIC_PASSWORD": target.password or ""}
    if target.kind == "rest":
        return Repo(env={**env, "RESTIC_REPOSITORY": target.url})
    if target.kind == "s3":
        return Repo(env={**env, "RESTIC_REPOSITORY": target.url,
                         "AWS_ACCESS_KEY_ID": target.access_key_id or "",
                         "AWS_SECRET_ACCESS_KEY": target.secret_access_key or ""})
    assert target_node is not None
    path = host_path(target_node, target.path)
    if target_node.connection_type != "ssh":
        # The machine running HomeOrch: mounted directly (only its own jobs can get here).
        return Repo(env={**env, "RESTIC_REPOSITORY": "/repo"}, mounts=[f"{path}:/repo"])
    # Over SFTP as the node's SSH user, even from the node itself, so every file in the
    # repository belongs to that user (a root container writing directly would leave files
    # the SFTP user can't change).
    ssh = " ".join(shlex.quote(a) for a in [
        "ssh", "-i", f"{SSH_DIR_IN_CONTAINER}/id_ed25519",
        "-o", f"UserKnownHostsFile={SSH_DIR_IN_CONTAINER}/known_hosts",
        "-o", "StrictHostKeyChecking=accept-new", "-o", "BatchMode=yes", "-o", "ServerAliveInterval=60",
        "-p", str(target_node.ssh_port), f"{target_node.ssh_user}@{target_node.hostname}", "-s", "sftp",
    ])
    # The host in the URL is unused: sftp.command makes the connection.
    return Repo(env={**env, "RESTIC_REPOSITORY": f"sftp:homeorch@repo:{path}"},
                mounts=[f"{private_dir(run_node)}/ssh:{SSH_DIR_IN_CONTAINER}"],
                options=[f"sftp.command={ssh}"], sftp_target=target_node)


def env_file_content(env: Dict[str, str]) -> str:
    for key, value in env.items():
        if "\n" in value or "\r" in value:
            raise BackupError(f"{key} can't contain a line break")
    return "".join(f"{k}={v}\n" for k, v in env.items())


@dataclass
class Session:
    """One node, prepared to run restic containers against one repository."""
    executor: ex.Executor
    node: Node
    repo: Repo
    run_id: str
    env_file: str
    steps: int = 0

    def docker(self, args: List[str], mounts: Optional[List[str]] = None, merge_stderr: bool = True) -> str:
        self.steps += 1
        cmd = ["docker", "run", "--rm", "--name", f"homeorch-backup-{self.run_id[:12]}-{self.steps}",
               "--label", f"homeorch.backup={self.run_id}", "--hostname", "homeorch",
               "--env-file", self.env_file, "-v", f"{backups_dir(self.node)}/.cache:/root/.cache/restic"]
        for mount in self.repo.mounts + (mounts or []):
            cmd += ["-v", mount]
        cmd.append(settings.restic_image)
        for option in self.repo.options:
            cmd += ["-o", option]
        return " ".join(shlex.quote(a) for a in cmd + args) + (" 2>&1" if merge_stderr else "")


def open_session(node: Node, target: BackupTarget, target_node: Optional[Node], run_id: str,
                 ssh_key: Optional[Dict[str, str]]) -> Iterator[str]:
    """Generator: yields log lines, then returns the Session (via StopIteration.value)."""
    repo = repository(target, node, target_node)
    executor = ex.get_executor(node, timeout=15)
    try:
        version = executor.run("docker version --format '{{.Server.Version}}'", timeout=30)
        if not version.ok:
            raise BackupError(f"Docker isn't usable on {node.name}: "
                              f"{(version.stderr or version.stdout).strip()[-300:]}")
        pdir = private_dir(node)
        q = shlex.quote(pdir)
        result = executor.run(f"mkdir -p {q}/ssh && chmod 700 {q} {q}/ssh", timeout=30)
        if not result.ok:
            raise BackupError(f"Can't create {pdir} on {node.name}: {(result.stderr or result.stdout).strip()}")
        env_file = f"{pdir}/{target.id}.env"
        executor.write_file(env_file, env_file_content(repo.env), mode=0o600)
        if repo.sftp_target is not None:
            if not ssh_key:
                raise BackupError("No SFTP key: HomeOrch couldn't create one.")
            yield f"Authorising {node.name} to write to {repo.sftp_target.name} over SFTP...\n"
            authorize_key(repo.sftp_target, ssh_key["public"])
            executor.write_file(f"{pdir}/ssh/id_ed25519", ssh_key["private"], mode=0o600)
    except Exception:
        executor.close()
        raise
    return Session(executor=executor, node=node, repo=repo, run_id=run_id, env_file=env_file)


def authorize_key(node: Node, public_key: str) -> None:
    line = shlex.quote(authorized_keys_line(public_key))
    with ex.get_executor(node, timeout=15) as executor:
        result = executor.run(
            "mkdir -p ~/.ssh && chmod 700 ~/.ssh && touch ~/.ssh/authorized_keys && "
            f"chmod 600 ~/.ssh/authorized_keys && (grep -qxF {line} ~/.ssh/authorized_keys || "
            f"echo {line} >> ~/.ssh/authorized_keys)", timeout=30)
    if not result.ok:
        raise BackupError(f"Couldn't add HomeOrch's backup key on {node.name}: "
                          f"{(result.stderr or result.stdout).strip()[-300:]}")


# ---------------------------------------------------------------------------
# Running restic
# ---------------------------------------------------------------------------

@dataclass
class Outcome:
    status: str = "error"
    summary: str = ""
    snapshot_id: Optional[str] = None
    stats: Optional[BackupStats] = None
    initialized: bool = False
    # Containers stopped for the run that couldn't be started again: the run is reported as failed.
    restart_failed: List[str] = field(default_factory=list)


class Cancelled(Exception):
    pass


def _stream(session: Session, command: str, stop: threading.Event, codes: List[int],
            transform: Optional[Callable[[str], Optional[str]]] = None) -> Iterator[str]:
    """Runs a command, yielding its output lines (through ``transform``, which may drop them).
    Appends the exit code to ``codes``; raises Cancelled when stopped."""
    for line in session.executor.stream(command, stop=stop):
        code = parse_exit_marker(line)
        if code is not None:
            codes.append(code)
            return
        out = transform(line) if transform else line
        if out:
            yield out
    if stop.is_set():
        # The container outlives our SSH channel: remove it before any cleanup (such as starting
        # the stopped containers again) can run, so a cancelled restore never writes under a live app.
        remove_containers(session.executor, session.run_id)
        raise Cancelled()
    codes.append(-1)


def ensure_repository(session: Session, stop: threading.Event, outcome: Outcome) -> Iterator[str]:
    codes: List[int] = []
    output: List[str] = []
    for line in _stream(session, session.docker(["cat", "config", "--quiet"]), stop, codes,
                        transform=lambda line: output.append(line) and None):
        yield line
    if codes[-1] == 0:
        outcome.initialized = True
        return
    text = "".join(output)
    if codes[-1] != EXIT_NO_REPOSITORY and "does not exist" not in text and "no such file" not in text.lower():
        raise BackupError(f"Can't open the repository (exit {codes[-1]}): {text.strip()[-500:]}")
    yield "No repository there yet, creating it...\n"
    codes.clear()
    yield from _stream(session, session.docker(["init"]), stop, codes)
    if codes[-1] != 0:
        raise BackupError(f"restic init failed (exit {codes[-1]}).")
    outcome.initialized = True


def _format_backup_line(stats: BackupStats, holder: Dict[str, str]) -> Callable[[str], Optional[str]]:
    def transform(line: str) -> Optional[str]:
        try:
            msg = json.loads(line)
        except ValueError:
            return line  # docker pull progress, warnings
        if not isinstance(msg, dict):
            return line
        kind = msg.get("message_type")
        if kind == "status":
            return None
        if kind == "error":
            stats.errors += 1
            err = msg.get("error") or {}
            text = err.get("message") if isinstance(err, dict) else str(err)
            return f"error: {msg.get('item') or ''} {text}\n"
        if kind == "summary":
            for name in BackupStats.model_fields:
                if name in msg:
                    setattr(stats, name, msg[name])
            stats.duration_seconds = float(msg.get("total_duration") or 0)
            holder["snapshot_id"] = msg.get("snapshot_id") or ""
            return (f"Snapshot {holder['snapshot_id'][:8]}: {stats.files_new} new, {stats.files_changed} changed, "
                    f"{stats.files_unmodified} unchanged files; {human_bytes(stats.data_added)} added of "
                    f"{human_bytes(stats.total_bytes_processed)} in {stats.duration_seconds:.0f}s.\n")
        if kind == "verbose_status":
            return None
        return line
    return transform


def retention_args(retention: BackupRetention) -> List[str]:
    args = []
    for name in ("last", "daily", "weekly", "monthly", "yearly"):
        n = getattr(retention, f"keep_{name}")
        if n:
            args += [f"--keep-{name}", str(n)]
    return args


def _containers_running(executor: ex.Executor, names: List[str]) -> List[str]:
    if not names:
        return []
    result = executor.run("docker ps --format '{{.Names}}'", timeout=30)
    running = set(result.stdout.split())
    return [n for n in names if n in running]


def _stop_containers(executor: ex.Executor, names: List[str]) -> Iterator[str]:
    if names:
        yield f"Stopping {', '.join(names)}...\n"
        result = executor.run("docker stop -t 60 " + " ".join(shlex.quote(n) for n in names), timeout=180)
        if not result.ok:
            raise BackupError(f"Couldn't stop {', '.join(names)}: {(result.stderr or result.stdout).strip()[-300:]}")


def _start_containers(executor: ex.Executor, names: List[str], outcome: Outcome) -> Iterator[str]:
    if names:
        yield f"Starting {', '.join(names)} again...\n"
        result = executor.run("docker start " + " ".join(shlex.quote(n) for n in names), timeout=180)
        if not result.ok:
            running = set(_containers_running(executor, names))
            outcome.restart_failed += [n for n in names if n not in running and n not in outcome.restart_failed]
            yield f"ERROR: couldn't start them again: {(result.stderr or result.stdout).strip()[-300:]}\n"


def run_backup(node: Node, job: BackupJob, target: BackupTarget, target_node: Optional[Node], run_id: str,
               ssh_key: Optional[Dict[str, str]], staged_db: Optional[str], outcome: Outcome,
               stop: threading.Event) -> Iterator[str]:
    session = yield from open_session(node, target, target_node, run_id, ssh_key)
    executor = session.executor
    stopped: List[str] = []
    staged_remote = f"{private_dir(node)}/staging/homelab.db"
    try:
        mounts, paths = [], []
        for source in job.sources:
            if source.kind == "path":
                p = host_path(node, source.value)
                check = executor.run(f"test -e {shlex.quote(p)}", timeout=30)
                if not check.ok:
                    raise BackupError(f"{p} doesn't exist on {node.name}.")
                mounts.append(f"{p}:{HOSTFS}{p}:ro")
            elif source.kind == "volume":
                # docker run would silently create a missing volume, and back up nothing.
                check = executor.run(f"docker volume inspect {shlex.quote(source.value)}", timeout=30)
                if not check.ok:
                    raise BackupError(f"Docker volume {source.value} doesn't exist on {node.name}.")
                mounts.append(f"{source.value}:{VOLUMES}/{source.value}:ro")
            else:
                if not staged_db:
                    raise BackupError("No copy of HomeOrch's database to back up.")
                yield "Copying a snapshot of HomeOrch's database to the node...\n"
                q = shlex.quote(f"{private_dir(node)}/staging")
                executor.run(f"mkdir -p {q} && chmod 700 {q}", timeout=30)
                executor.upload_file(staged_db, staged_remote, mode=0o600)
                mounts.append(f"{private_dir(node)}/staging:{HOMEORCH}:ro")
            paths.append(container_path(source.kind, source.value, node))

        yield from ensure_repository(session, stop, outcome)
        codes: List[int] = []
        yield from _stream(session, session.docker(["unlock"]), stop, codes)

        stopped = _containers_running(executor, job.stop_containers)
        yield from _stop_containers(executor, stopped)

        args = ["backup", "--json", "--host", node.id, "--tag", "homeorch", "--tag", f"job:{job.id}"]
        for pattern in job.excludes:
            args += ["--exclude", host_exclude(pattern)]
        stats, holder = BackupStats(), {}
        yield f"Backing up {', '.join(strip_prefix(p) for p in paths)} to {target.name}...\n"
        codes = []
        yield from _stream(session, session.docker(args + ["--"] + paths, mounts), stop, codes,
                           transform=_format_backup_line(stats, holder))
        yield from _start_containers(executor, stopped, outcome)
        stopped = []
        code = codes[-1]
        if code not in (0, EXIT_INCOMPLETE) or not holder.get("snapshot_id"):
            raise BackupError(f"restic backup failed (exit {code}).")
        outcome.snapshot_id = holder["snapshot_id"]
        outcome.stats = stats
        outcome.status = "success" if code == 0 else "warning"
        outcome.summary = (f"{human_bytes(stats.data_added)} added, {stats.files_new} new and "
                           f"{stats.files_changed} changed files.")
        if code == EXIT_INCOMPLETE:
            outcome.summary += f" {stats.errors or 'Some'} file(s) couldn't be read."

        keep = retention_args(job.retention)
        if keep:
            yield "Applying the retention policy...\n"
            forget = ["forget", "--host", node.id, "--tag", f"job:{job.id}", "--group-by", "host,tags", *keep]
            if job.retention.prune:
                forget.append("--prune")
            codes = []
            yield from _stream(session, session.docker(forget), stop, codes)
            if codes[-1] != 0:
                outcome.status = "warning"
                outcome.summary += f" Retention (forget) failed with exit {codes[-1]}."
    finally:
        if stopped:
            yield from _start_containers(executor, stopped, outcome)
        if staged_db:
            executor.run(f"rm -f {shlex.quote(staged_remote)}", timeout=30)
        executor.close()


def run_check(node: Node, target: BackupTarget, target_node: Optional[Node], run_id: str,
              ssh_key: Optional[Dict[str, str]], outcome: Outcome, stop: threading.Event,
              read_data_percent: int = 0) -> Iterator[str]:
    session = yield from open_session(node, target, target_node, run_id, ssh_key)
    try:
        yield from ensure_repository(session, stop, outcome)
        args = ["check"]
        if read_data_percent:
            args.append(f"--read-data-subset={read_data_percent}%")
        codes: List[int] = []
        yield from _stream(session, session.docker(args), stop, codes)
        if codes[-1] != 0:
            raise BackupError(f"restic check found problems (exit {codes[-1]}).")
        outcome.status = "success"
        outcome.summary = "No errors were found." + (f" Read {read_data_percent}% of the data."
                                                     if read_data_percent else "")
    finally:
        session.executor.close()


def restore_mounts(paths: List[str]) -> List[str]:
    """In-place restore: each snapshot path mounted read-write at its original location."""
    mounts = []
    for p in paths:
        if p.startswith(HOSTFS + "/"):
            mounts.append(f"{p[len(HOSTFS):]}:{p}")
        elif p.startswith(VOLUMES + "/"):
            mounts.append(f"{p[len(VOLUMES) + 1:]}:{p}")
    return mounts


def run_restore(node: Node, target: BackupTarget, target_node: Optional[Node], run_id: str,
                ssh_key: Optional[Dict[str, str]], snapshot: BackupSnapshot, mode: str, dest: str,
                include: str, stop_containers: List[str], outcome: Outcome,
                stop: threading.Event) -> Iterator[str]:
    session = yield from open_session(node, target, target_node, run_id, ssh_key)
    executor = session.executor
    stopped: List[str] = []
    try:
        codes: List[int] = []
        if mode == "folder":
            source = f"{snapshot.id}:{include}" if include else snapshot.id
            yield f"Restoring {strip_prefix(include) if include else 'the snapshot'} into {dest} on {node.name}...\n"
            yield from _stream(session, session.docker(["restore", source, "--target", "/restore"],
                                                       [f"{dest}:/restore"]), stop, codes)
        else:
            mounts = restore_mounts(snapshot.paths)
            if not mounts:
                raise BackupError("Nothing in this snapshot can be restored in place.")
            stopped = _containers_running(executor, stop_containers)
            yield from _stop_containers(executor, stopped)
            args = ["restore", snapshot.id, "--target", "/", "--exclude", HOMEORCH]
            if include:
                args += ["--include", include]
            yield f"Restoring {strip_prefix(include) if include else 'the snapshot'} in place on {node.name}...\n"
            yield from _stream(session, session.docker(args, mounts), stop, codes)
            yield from _start_containers(executor, stopped, outcome)
            stopped = []
        if codes[-1] != 0:
            raise BackupError(f"restic restore failed (exit {codes[-1]}).")
        outcome.status = "success"
        outcome.summary = (f"Restored into {dest} on {node.name}." if mode == "folder"
                           else f"Restored in place on {node.name}.")
    finally:
        if stopped:
            yield from _start_containers(executor, stopped, outcome)
        executor.close()


def list_snapshots(node: Node, target: BackupTarget, target_node: Optional[Node], run_id: str,
                   ssh_key: Optional[Dict[str, str]]) -> List[dict]:
    """``restic snapshots --json`` from ``node``. Raises BackupError, with code 10 meaning no repository."""
    gen = open_session(node, target, target_node, run_id, ssh_key)
    try:
        while True:
            next(gen)
    except StopIteration as done:
        session: Session = done.value
    try:
        result = session.executor.run(session.docker(["snapshots", "--json"], merge_stderr=False), timeout=300)
    finally:
        session.executor.close()
    if result.exit_code == EXIT_NO_REPOSITORY:
        raise NoRepository("The repository hasn't been created yet. It is created by the first backup.")
    if not result.ok:
        raise BackupError(f"restic snapshots failed (exit {result.exit_code}): "
                          f"{(result.stderr or result.stdout).strip()[-500:]}")
    return parse_snapshots_json(result.stdout)


class NoRepository(BackupError):
    pass


def parse_snapshots_json(text: str) -> List[dict]:
    # Docker may print pull progress first; the JSON array is the last line.
    for line in reversed(text.strip().splitlines()):
        line = line.strip()
        if line.startswith("["):
            data = json.loads(line)
            return data if isinstance(data, list) else []
    if not text.strip():
        return []
    raise BackupError(f"Unexpected output from restic snapshots: {text.strip()[-300:]}")


def to_snapshot(raw: dict, node_ids: set) -> BackupSnapshot:
    tags = raw.get("tags") or []
    job_id = next((t[4:] for t in tags if t.startswith("job:")), None)
    host = raw.get("hostname") or ""
    summary = raw.get("summary") or {}
    return BackupSnapshot(
        id=raw.get("id", ""), short_id=raw.get("short_id") or raw.get("id", "")[:8],
        time=raw.get("time", ""), hostname=host, node_id=host if host in node_ids else None, job_id=job_id,
        paths=raw.get("paths") or [], tags=tags,
        files=summary.get("total_files_processed"), size=summary.get("total_bytes_processed"),
    )


def human_bytes(n: Optional[float]) -> str:
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def remove_containers(executor: ex.Executor, run_id: str) -> None:
    """Removes the run's restic container (it would otherwise keep going without its SSH session)."""
    executor.run(f"docker ps -q --filter label=homeorch.backup={shlex.quote(run_id)} | xargs -r docker rm -f",
                 timeout=60)


def cancel(node: Node, run_id: str) -> None:
    with ex.get_executor(node, timeout=15) as executor:
        remove_containers(executor, run_id)

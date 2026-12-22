"""
One-off container jobs: model training, fine-tuning, batch inference, data prep.

A job is a detached ``docker run`` on a chosen node, labelled ``homeorch.job=<id>``
so it can be tracked, its logs streamed, and cancelled from the dashboard.
"""
import json
import re
import shlex
import threading
from typing import Iterator, Optional

from app.models import Job, Node
from app.services import executor as ex
from app.services.docker_ops import DockerError

ENV_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def container_name_for(job_id: str) -> str:
    return f"homeorch-job-{job_id}"


def _host_path(node: Node, path: str) -> str:
    # docker run needs absolute bind sources; relative paths live under the node's deploy dir.
    if path.startswith("./"):
        return f"{node.deploy_dir.rstrip('/')}/{path[2:]}"
    return path


def build_run_command(job: Job, node: Node) -> str:
    # --init: as PID 1 most programs ignore the stop signal, so every stop would take the full timeout.
    args = ["docker", "run", "-d", "--init", "--name", job.container_name, "--label", f"homeorch.job={job.id}",
            "--log-driver", "json-file", "--log-opt", "max-size=10m", "--log-opt", "max-file=3"]
    if job.gpus:
        if node.gpu_vendor in ("intel", "amd"):
            args += ["--device", "/dev/dri"]
            if node.gpu_vendor == "amd":
                args += ["--device", "/dev/kfd"]
        else:
            # Docker needs the inner quotes when listing several devices.
            args += ["--gpus", f'"{job.gpus}"' if job.gpus.startswith("device=") else job.gpus]
    if job.shm_size:
        args += ["--shm-size", job.shm_size]
    if job.ipc_host:
        args += ["--ipc", "host"]
    if job.workdir:
        args += ["-w", job.workdir]
    for key, value in job.env.items():
        if not ENV_KEY_RE.match(key):
            raise DockerError(f"Invalid environment variable name: {key!r}")
        args += ["-e", f"{key}={value}"]
    for vol in job.volumes:
        mode = "ro" if vol.mode == "ro" else "rw"
        args += ["-v", f"{_host_path(node, vol.host_path)}:{vol.container_path}:{mode}"]
    args.append(job.image)
    args += job.command
    return " ".join(shlex.quote(a) for a in args)


def launch_job(node: Node, job: Job) -> str:
    command = build_run_command(job, node)
    with ex.get_executor(node) as executor:
        result = executor.run(command, timeout=3600)  # may pull a large image first
    if result.exit_code == ex.NO_ANSWER:
        raise ex.ExecutorError(result.stderr)  # the container may have started all the same
    if not result.ok:
        raise DockerError((result.stderr or result.stdout).strip()[-2000:] or "docker run failed")
    return result.stdout.strip()[:12]


def refresh_job_status(node: Node, job: Job) -> Job:
    if job.status in ("queued", "succeeded", "failed", "cancelled"):
        return job
    try:
        with ex.get_executor(node, timeout=5) as executor:
            result = executor.run(f"docker inspect --format '{{{{json .State}}}}' {shlex.quote(job.container_name)}")
    except ex.ExecutorError:
        return job  # node offline: keep the last known status

    if result.exit_code == ex.NO_ANSWER:
        return job
    if not result.ok:
        job.status = "unknown"
        job.error = "Container no longer exists on the node."
        return job
    try:
        state = json.loads(result.stdout.strip())
    except json.JSONDecodeError:
        return job

    status = str(state.get("Status", "")).lower()
    job.started_at = state.get("StartedAt") or job.started_at
    if status in ("running", "paused", "restarting"):
        job.status = "running"
    elif status == "created":
        job.status = "pending"
    elif status in ("exited", "dead"):
        job.exit_code = state.get("ExitCode")
        job.finished_at = state.get("FinishedAt")
        job.status = "succeeded" if job.exit_code == 0 else "failed"
        if state.get("Error"):
            job.error = state["Error"]
    return job


def cancel_job(node: Node, job: Job, grace: int = 30) -> None:
    with ex.get_executor(node) as executor:
        result = executor.run(f"docker stop -t {int(grace)} {shlex.quote(job.container_name)}", timeout=grace + 30)
    if not result.ok and "No such container" not in result.stderr:
        raise DockerError(result.stderr.strip() or "docker stop failed")


def remove_job_container(node: Node, job: Job) -> None:
    with ex.get_executor(node) as executor:
        executor.run(f"docker rm -f {shlex.quote(job.container_name)}", timeout=60)


def job_logs(node: Node, job: Job, tail: int = 500) -> str:
    tail = max(1, min(int(tail), 20000))
    with ex.get_executor(node) as executor:
        result = executor.run(f"docker logs --tail {tail} {shlex.quote(job.container_name)} 2>&1", timeout=30)
    if not result.ok:
        raise DockerError(result.stdout.strip() or result.stderr.strip() or "docker logs failed")
    return result.stdout


def follow_job_logs(node: Node, job: Job, tail: int, stop: threading.Event) -> Iterator[str]:
    tail = max(1, min(int(tail), 20000))
    with ex.get_executor(node) as executor:
        for line in executor.stream(f"docker logs -f --tail {tail} {shlex.quote(job.container_name)} 2>&1", stop=stop):
            if ex.parse_exit_marker(line) is None:
                yield line

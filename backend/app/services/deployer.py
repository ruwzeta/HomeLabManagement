import shlex
import threading
from typing import Iterator

import yaml

from app.models import Node
from app.services import executor as ex


def deploy_stack(
    node: Node,
    compose_yaml: str,
    env_content: str,
    pull: bool,
    stop: threading.Event,
) -> Iterator[str]:
    """Writes docker-compose.yml + .env to the node and runs `docker compose up -d`.

    Yields log output; the last line is "[SUCCESS] ..." or "[ERROR] ...".
    """
    yield f"[INFO] Initiating deployment to {node.name} ({node.hostname}, {node.connection_type})...\n"
    try:
        executor = ex.get_executor(node, timeout=10)
    except ex.ExecutorError as e:
        yield f"[ERROR] {e}\n"
        return

    with executor:
        deploy_dir = node.deploy_dir.rstrip("/") or "/"
        qdir = shlex.quote(deploy_dir)
        yield f"[INFO] Preparing target deployment directory: {deploy_dir}\n"
        mk = executor.run(f"mkdir -p {qdir}")
        if not mk.ok:
            yield f"[ERROR] Could not create {deploy_dir}: {mk.stderr.strip()}\n"
            return

        try:
            yield f"[INFO] Writing {deploy_dir}/docker-compose.yml...\n"
            executor.write_file(f"{deploy_dir}/docker-compose.yml", compose_yaml)
            yield f"[INFO] Writing {deploy_dir}/.env (mode 600)...\n"
            executor.write_file(f"{deploy_dir}/.env", env_content, mode=0o600)
        except Exception as e:
            yield f"[ERROR] Failed to write stack files: {e}\n"
            return
        yield "[SUCCESS] Stack configuration files transferred.\n"

        steps = [f"cd {qdir}"]
        if pull:
            # Images built on the node (catalog `build`) have nothing to pull. The flag
            # needs Compose 2.15+, so only use it when the stack builds something.
            builds = any("build" in s for s in (yaml.safe_load(compose_yaml) or {}).get("services", {}).values())
            steps.append("docker compose pull --ignore-buildable" if builds else "docker compose pull")
        steps.append("docker compose up -d --remove-orphans")
        steps.append("docker compose ps")
        command = " && ".join(steps) + " 2>&1"
        yield f"[EXEC] $ {command}\n\n"

        exit_code = None
        for line in executor.stream(command, stop=stop):
            code = ex.parse_exit_marker(line)
            if code is not None:
                exit_code = code
                continue
            yield line

    if exit_code == 0:
        yield f"\n[SUCCESS] Deployment completed successfully on {node.name}!\n"
    else:
        yield f"\n[ERROR] Deployment command exited with code {exit_code}.\n"


def stop_stack(node: Node, stop: threading.Event) -> Iterator[str]:
    """Runs `docker compose down` for the node's HomeOrch stack (volumes are kept)."""
    yield f"[INFO] Stopping stack on {node.name}...\n"
    try:
        executor = ex.get_executor(node, timeout=10)
    except ex.ExecutorError as e:
        yield f"[ERROR] {e}\n"
        return

    exit_code = None
    with executor:
        command = f"cd {shlex.quote(node.deploy_dir)} && docker compose down 2>&1"
        yield f"[EXEC] $ {command}\n\n"
        for line in executor.stream(command, stop=stop):
            code = ex.parse_exit_marker(line)
            if code is not None:
                exit_code = code
                continue
            yield line

    if exit_code == 0:
        yield f"\n[SUCCESS] Stack stopped on {node.name}.\n"
    else:
        yield f"\n[ERROR] docker compose down exited with code {exit_code}.\n"

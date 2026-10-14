import os
import io
import json
import logging
from typing import AsyncGenerator, Dict, Any, List
import paramiko
from app.models import Node, SSHTestResult

logger = logging.getLogger(__name__)

def _get_ssh_client(node: Node, timeout: int = 8) -> paramiko.SSHClient:
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())

    connect_kwargs: Dict[str, Any] = {
        "hostname": node.hostname,
        "port": node.ssh_port,
        "username": node.ssh_user,
        "timeout": timeout,
        "banner_timeout": timeout,
    }

    if node.ssh_auth_type == "password" and node.ssh_password:
        connect_kwargs["password"] = node.ssh_password
    elif node.ssh_auth_type == "key" and node.ssh_key_path:
        key_path = os.path.expanduser(node.ssh_key_path)
        if os.path.exists(key_path):
            try:
                connect_kwargs["key_filename"] = key_path
            except Exception as e:
                logger.warning(f"Failed to load SSH key from {key_path}: {e}")
        else:
            # If specified path doesn't exist, try default ssh keys
            default_keys = [
                os.path.expanduser("~/.ssh/id_rsa"),
                os.path.expanduser("~/.ssh/id_ed25519")
            ]
            for dk in default_keys:
                if os.path.exists(dk):
                    connect_kwargs["key_filename"] = dk
                    break

    client.connect(**connect_kwargs)
    return client

def test_node_ssh(node: Node) -> SSHTestResult:
    """
    Tests SSH connectivity and discovers remote Docker and OS capabilities.
    """
    try:
        client = _get_ssh_client(node, timeout=5)
    except Exception as e:
        return SSHTestResult(
            success=False,
            message=f"Connection failed: {str(e)}"
        )

    try:
        # Check OS release
        _, stdout, _ = client.exec_command("cat /etc/os-release | grep PRETTY_NAME | cut -d '=' -f 2 | tr -d '\"'")
        os_release = stdout.read().decode().strip() or "Linux"

        # Check Docker
        _, stdout, _ = client.exec_command("docker --version")
        docker_ver = stdout.read().decode().strip()
        docker_installed = bool(docker_ver)

        # Check Docker Compose
        _, stdout, _ = client.exec_command("docker compose version || docker-compose --version")
        compose_ver = stdout.read().decode().strip()
        compose_installed = bool(compose_ver)

        # Check System Load
        _, stdout, _ = client.exec_command("uptime")
        load = stdout.read().decode().strip()

        client.close()

        msg = f"Connected successfully! OS: {os_release}."
        if docker_installed:
            msg += f" Docker: {docker_ver}."
        else:
            msg += " Docker not detected in PATH."

        return SSHTestResult(
            success=True,
            message=msg,
            docker_installed=docker_installed,
            docker_compose_installed=compose_installed,
            docker_version=docker_ver if docker_installed else None,
            os_release=os_release,
            system_load=load
        )

    except Exception as e:
        return SSHTestResult(
            success=False,
            message=f"Connected but inspection failed: {str(e)}"
        )
    finally:
        try:
            client.close()
        except Exception:
            pass

def execute_remote_deploy_stream(
    node: Node,
    compose_yaml: str,
    env_content: str,
    pull: bool = True
) -> AsyncGenerator[str, None]:
    """
    SFTP transfers docker-compose.yml and .env, then runs docker compose up -d,
    yielding log output line by line.
    """
    yield f"[INFO] Initiating deployment to {node.name} ({node.hostname}:{node.ssh_port})...\n"
    
    try:
        client = _get_ssh_client(node, timeout=10)
    except Exception as e:
        yield f"[ERROR] Failed to establish SSH connection to {node.hostname}: {str(e)}\n"
        return

    try:
        sftp = client.open_sftp()
        deploy_dir = node.deploy_dir.rstrip("/")
        
        yield f"[INFO] Preparing target deployment directory: {deploy_dir}\n"
        # Run mkdir -p on remote host
        _, stdout, stderr = client.exec_command(f"mkdir -p '{deploy_dir}'")
        stdout.channel.recv_exit_status()

        # Upload docker-compose.yml
        compose_remote_path = f"{deploy_dir}/docker-compose.yml"
        yield f"[INFO] Writing {compose_remote_path} via SFTP...\n"
        with sftp.file(compose_remote_path, "w") as f:
            f.write(compose_yaml)

        # Upload .env
        env_remote_path = f"{deploy_dir}/.env"
        yield f"[INFO] Writing {env_remote_path} via SFTP...\n"
        with sftp.file(env_remote_path, "w") as f:
            f.write(env_content)

        sftp.close()
        yield "[SUCCESS] Stack configuration files transferred successfully.\n"

        cmd_parts = [f"cd '{deploy_dir}'"]
        if pull:
            cmd_parts.append("docker compose pull")
        cmd_parts.append("docker compose up -d --remove-orphans")
        cmd_parts.append("docker compose ps")

        full_command = " && ".join(cmd_parts)
        yield f"[EXEC] Running remote command:\n$ {full_command}\n\n"

        stdin, stdout, stderr = client.exec_command(full_command, get_pty=True)

        for line in iter(stdout.readline, ""):
            if not line:
                break
            yield line

        exit_code = stdout.channel.recv_exit_status()
        if exit_code == 0:
            yield f"\n[SUCCESS] Deployment completed successfully on {node.name}! (Exit Code 0)\n"
        else:
            err_output = stderr.read().decode()
            yield f"\n[ERROR] Command exited with code {exit_code}: {err_output}\n"

    except Exception as e:
        yield f"\n[EXCEPTION] An error occurred during deployment: {str(e)}\n"
    finally:
        try:
            client.close()
        except Exception:
            pass

def get_remote_containers_info(node: Node) -> List[Dict[str, Any]]:
    """
    Fetches running containers using `docker ps --format '{{json .}}'`
    """
    try:
        client = _get_ssh_client(node, timeout=5)
        _, stdout, _ = client.exec_command("docker ps --format '{{json .}}'")
        output = stdout.read().decode().strip()
        client.close()

        containers = []
        if output:
            for line in output.splitlines():
                line = line.strip()
                if line:
                    try:
                        containers.append(json.loads(line))
                    except Exception:
                        pass
        return containers
    except Exception as e:
        logger.warning(f"Failed to fetch containers from {node.hostname}: {e}")
        return []

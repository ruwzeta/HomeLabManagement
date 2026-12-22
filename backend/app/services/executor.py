"""
Command execution on homelab nodes.

Every node is reached through an ``Executor``: ``LocalExecutor`` runs commands on
the machine hosting HomeOrch (via the Docker socket / local shell), while
``SSHExecutor`` runs them agentlessly over SSH. Everything else in the backend
(container management, metrics, deployment, jobs) is written against this
interface so it works the same for both kinds of node.

All methods are blocking; call them from a worker thread (``asyncio.to_thread``
or ``iterate_blocking``) when used from request handlers.
"""
import base64
import logging
import os
import queue
import shlex
import shutil
import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterator, Optional

import paramiko

from app.config import settings
from app.models import Node

logger = logging.getLogger(__name__)


class ExecutorError(Exception):
    """Raised when a node cannot be reached."""


@dataclass
class CommandResult:
    exit_code: int
    stdout: str
    stderr: str

    @property
    def ok(self) -> bool:
        return self.exit_code == 0


class Executor:
    def run(self, command: str, timeout: Optional[int] = None) -> CommandResult:
        raise NotImplementedError

    def stream(self, command: str, stop: Optional[threading.Event] = None) -> Iterator[str]:
        """Yields combined stdout/stderr output line by line, then a final
        ``"\\x00EXIT:<code>"`` marker line with the exit status."""
        raise NotImplementedError

    def write_file(self, path: str, content: str, mode: int = 0o644) -> None:
        raise NotImplementedError

    def upload_file(self, local_path: str, path: str, mode: int = 0o600) -> None:
        """Copies a file from the machine running HomeOrch to the node."""
        raise NotImplementedError

    def read_file(self, path: str, max_bytes: int) -> bytes:
        """Reads a (possibly binary) file. Raises FileNotFoundError, or ValueError when it is over max_bytes."""
        q = shlex.quote(path)
        result = self.run(f"test -f {q} && stat -c %s {q} && base64 < {q}", timeout=120)
        if not result.ok:
            raise FileNotFoundError(path)
        size, _, data = result.stdout.partition("\n")
        if int(size.strip() or 0) > max_bytes:
            raise ValueError(f"{path} is larger than {max_bytes // 2**20} MB")
        return base64.b64decode(data)

    def realpath(self, path: str) -> str:
        """The path with every symlink resolved. Raises FileNotFoundError if it doesn't exist."""
        result = self.run(f"realpath -e -- {shlex.quote(path)}")
        if not result.ok or not result.stdout.strip():
            raise FileNotFoundError(path)
        return result.stdout.strip()

    def close(self) -> None:
        pass

    def __enter__(self) -> "Executor":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()


EXIT_MARKER = "\x00EXIT:"
NO_ANSWER = 124  # exit code when a command timed out or the connection was lost: it may still have run


def parse_exit_marker(line: str) -> Optional[int]:
    if line.startswith(EXIT_MARKER):
        try:
            return int(line[len(EXIT_MARKER):].strip())
        except ValueError:
            return -1
    return None


# ---------------------------------------------------------------------------
# Local execution
# ---------------------------------------------------------------------------

class LocalExecutor(Executor):
    def run(self, command: str, timeout: Optional[int] = None) -> CommandResult:
        try:
            proc = subprocess.run(
                ["/bin/sh", "-c", command],
                capture_output=True,
                text=True,
                timeout=timeout or settings.command_timeout,
            )
        except subprocess.TimeoutExpired as e:
            return CommandResult(NO_ANSWER, e.stdout or "", f"Command timed out: {command}")
        except OSError as e:
            raise ExecutorError(f"Local execution failed: {e}") from e
        return CommandResult(proc.returncode, proc.stdout, proc.stderr)

    def stream(self, command: str, stop: Optional[threading.Event] = None) -> Iterator[str]:
        proc = subprocess.Popen(
            ["/bin/sh", "-c", command],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )
        lines: "queue.Queue[Optional[str]]" = queue.Queue()

        def reader() -> None:
            assert proc.stdout is not None
            for line in proc.stdout:
                lines.put(line)
            lines.put(None)

        threading.Thread(target=reader, daemon=True).start()
        try:
            while True:
                if stop is not None and stop.is_set():
                    proc.kill()
                    return
                try:
                    line = lines.get(timeout=0.5)
                except queue.Empty:
                    continue
                if line is None:
                    break
                yield line
            yield f"{EXIT_MARKER}{proc.wait()}\n"
        finally:
            if proc.poll() is None:
                proc.kill()

    def write_file(self, path: str, content: str, mode: int = 0o644) -> None:
        target = Path(os.path.expanduser(path))
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content)
        os.chmod(target, mode)

    def upload_file(self, local_path: str, path: str, mode: int = 0o600) -> None:
        target = Path(os.path.expanduser(path))
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(local_path, target)
        os.chmod(target, mode)

    def read_file(self, path: str, max_bytes: int) -> bytes:
        target = Path(os.path.expanduser(path))
        if not target.is_file():
            raise FileNotFoundError(path)
        if target.stat().st_size > max_bytes:
            raise ValueError(f"{path} is larger than {max_bytes // 2**20} MB")
        return target.read_bytes()

    def realpath(self, path: str) -> str:
        target = Path(os.path.expanduser(path))
        if not target.exists():
            raise FileNotFoundError(path)
        return str(target.resolve())


# ---------------------------------------------------------------------------
# SSH execution
# ---------------------------------------------------------------------------

def _connect_ssh(node: Node, timeout: int) -> paramiko.SSHClient:
    client = paramiko.SSHClient()
    client.load_system_host_keys()
    known_hosts = settings.known_hosts_path
    known_hosts.touch(exist_ok=True)
    # Trust on first use: unknown hosts are recorded in known_hosts, and a host
    # whose key later changes is rejected with BadHostKeyException.
    client.load_host_keys(str(known_hosts))
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())

    connect_kwargs: Dict[str, Any] = {
        "hostname": node.hostname,
        "port": node.ssh_port,
        "username": node.ssh_user,
        "timeout": timeout,
        "banner_timeout": timeout,
        "auth_timeout": timeout,
    }

    if node.ssh_auth_type == "password":
        connect_kwargs["password"] = node.ssh_password or ""
        connect_kwargs["look_for_keys"] = False
        connect_kwargs["allow_agent"] = False
    elif node.ssh_key_path:
        key_path = os.path.expanduser(node.ssh_key_path)
        if os.path.exists(key_path):
            connect_kwargs["key_filename"] = key_path
        # Otherwise fall back to paramiko's default key discovery / SSH agent.

    try:
        client.connect(**connect_kwargs)
    except paramiko.BadHostKeyException as e:
        raise ExecutorError(
            f"SSH host key for {node.hostname} changed! Remove its entry from "
            f"{known_hosts} if the change is expected."
        ) from e
    except Exception as e:
        raise ExecutorError(f"SSH connection to {node.hostname}:{node.ssh_port} failed: {e}") from e
    return client


class SSHExecutor(Executor):
    def __init__(self, node: Node, timeout: Optional[int] = None):
        self.node = node
        self._client = _connect_ssh(node, timeout or settings.ssh_connect_timeout)

    def run(self, command: str, timeout: Optional[int] = None) -> CommandResult:
        try:
            _, stdout, stderr = self._client.exec_command(command, timeout=timeout or settings.command_timeout)
            out = stdout.read().decode(errors="replace")
            err = stderr.read().decode(errors="replace")
            code = stdout.channel.recv_exit_status()
        except Exception as e:  # socket.timeout, SSHException...
            return CommandResult(NO_ANSWER, "", f"Remote command failed: {e}")
        return CommandResult(code, out, err)

    def stream(self, command: str, stop: Optional[threading.Event] = None) -> Iterator[str]:
        transport = self._client.get_transport()
        if transport is None:
            raise ExecutorError("SSH transport is closed")
        channel = transport.open_session()
        channel.set_combine_stderr(True)
        channel.settimeout(0.5)
        channel.exec_command(command)
        buffer = b""
        try:
            while True:
                if stop is not None and stop.is_set():
                    return
                try:
                    chunk = channel.recv(4096)
                except TimeoutError:
                    continue
                except Exception as e:
                    if "timed out" in str(e):
                        continue
                    raise
                if not chunk:
                    break
                buffer += chunk
                while b"\n" in buffer:
                    line, buffer = buffer.split(b"\n", 1)
                    yield line.decode(errors="replace") + "\n"
            if buffer:
                yield buffer.decode(errors="replace")
            yield f"{EXIT_MARKER}{channel.recv_exit_status()}\n"
        finally:
            channel.close()

    def write_file(self, path: str, content: str, mode: int = 0o644) -> None:
        sftp = self._client.open_sftp()
        try:
            with sftp.file(path, "w") as f:
                f.write(content)
            sftp.chmod(path, mode)
        finally:
            sftp.close()

    def upload_file(self, local_path: str, path: str, mode: int = 0o600) -> None:
        sftp = self._client.open_sftp()
        try:
            # Created with the final mode, so the file is never readable by others in between.
            with sftp.file(path, "wb") as f:
                sftp.chmod(path, mode)
                with open(local_path, "rb") as src:
                    shutil.copyfileobj(src, f, 1 << 20)
        finally:
            sftp.close()

    def read_file(self, path: str, max_bytes: int) -> bytes:
        sftp = self._client.open_sftp()
        try:
            try:
                size = sftp.stat(path).st_size or 0
            except IOError as e:
                raise FileNotFoundError(path) from e
            if size > max_bytes:
                raise ValueError(f"{path} is larger than {max_bytes // 2**20} MB")
            with sftp.file(path, "rb") as f:
                return f.read()
        finally:
            sftp.close()

    def realpath(self, path: str) -> str:
        sftp = self._client.open_sftp()
        try:
            resolved = sftp.normalize(path)  # the server's realpath(), so symlinks are followed
            sftp.stat(resolved)
            return resolved
        except IOError as e:
            raise FileNotFoundError(path) from e
        finally:
            sftp.close()

    def close(self) -> None:
        try:
            self._client.close()
        except Exception:
            pass


def get_executor(node: Node, timeout: Optional[int] = None) -> Executor:
    """Opens an executor for the node. Raises ExecutorError if unreachable.

    Tests replace this function to inject a fake executor.
    """
    if node.connection_type == "local":
        return LocalExecutor()
    return SSHExecutor(node, timeout=timeout)

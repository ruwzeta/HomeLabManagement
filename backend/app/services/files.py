"""
File access on every node: browse, preview, upload, download, rename, delete, and copy or
move between machines.

Paths are SFTP-style POSIX strings everywhere in the API. Windows nodes run the OpenSSH
Server that ships with Windows, whose SFTP server spells paths ``/C:/Users/me``; ``/`` on
such a node is the list of drives. The ``local`` node (the machine running HomeOrch) is
read with ``os`` directly.

Linux nodes are browsed as the SSH user. Root access is opt-in per node: a sudoers rule
lets that user start the SFTP server as root (``sudo -n <sftp-server>``), and nothing else.

All functions are blocking; call them from worker threads.
"""
import errno
import io
import logging
import os
import posixpath
import re
import shlex
import stat
import threading
import time
import uuid
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import BinaryIO, Callable, Dict, Iterator, List, Optional, Tuple

import paramiko

from app.config import settings
from app.models import FileEntry, FileNodeInfo, FileRoot, FileTransfer, FileTransferRequest, Node
from app.services import executor as ex

logger = logging.getLogger(__name__)

SUDOERS_PATH = "/etc/sudoers.d/homeorch-files"
SFTP_SERVER_PATHS = ("/usr/lib/openssh/sftp-server", "/usr/libexec/openssh/sftp-server",
                     "/usr/lib/ssh/sftp-server", "/usr/libexec/sftp-server", "/usr/lib/sftp-server")
SSH_USER_RE = re.compile(r"^[a-z_][a-z0-9_.-]{0,31}$")
DRIVE_RE = re.compile(r"^/?([A-Za-z]):(?:[\\/]|$)")
CHUNK = 1 << 20
PREVIEW_BYTES = 512 * 1024
PART_SUFFIX = ".homeorch-part"

# Windows marks these hidden or system, but SFTP can't report that attribute, so they're
# treated like Linux dotfiles: shown only with "Show hidden".
WINDOWS_HIDDEN = {n.lower() for n in (
    "$Recycle.Bin", "$WinREAgent", "$SysReset", "$Windows.~BT", "$Windows.~WS", "Config.Msi", "Recovery",
    "System Volume Information", "Documents and Settings", "pagefile.sys", "hiberfil.sys", "swapfile.sys",
    "DumpStack.log", "DumpStack.log.tmp", "desktop.ini", "thumbs.db", "Application Data", "Cookies",
    "Local Settings", "My Documents", "NetHood", "PrintHood", "Recent", "SendTo", "Start Menu", "Templates",
    "My Music", "My Pictures", "My Videos", "AppData", "ProgramData", "IntelGraphicsProfiles",
)}
WINDOWS_BAD_CHARS = re.compile(r'[<>:"\\|?*\x00-\x1f]')
WINDOWS_RESERVED = re.compile(r"^(con|prn|aux|nul|com[1-9]|lpt[1-9])(\..*)?$", re.IGNORECASE)


class FileError(Exception):
    def __init__(self, detail: str, status_code: int = 400):
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

def clean_path(path: str) -> str:
    """Normalises a path typed by the user or sent by the UI.

    ``C:\\Users\\me`` and ``/c:/Users/me/`` both become ``/C:/Users/me``, and a bare drive
    is ``/C:/``. POSIX paths are normalised; relative paths are kept relative (to home).
    """
    path = (path or "").strip()
    if not path:
        return "."
    drive = DRIVE_RE.match(path)
    if drive:
        rest = path[drive.end():].replace("\\", "/")
        rest = posixpath.normpath("/" + rest).lstrip("/") if rest.strip("/") else ""
        return f"/{drive.group(1).upper()}:/{rest}"
    if "\x00" in path:
        raise FileError("Paths can't contain NUL characters.")
    norm = posixpath.normpath(path)
    return "/" if norm.startswith("//") else norm


def join(directory: str, name: str) -> str:
    if not name or name in (".", "..") or "/" in name or "\x00" in name:
        raise FileError(f"Invalid file name: {name!r}")
    return clean_path(directory.rstrip("/") + "/" + name) if directory != "/" else "/" + name


def parent_of(path: str) -> Optional[str]:
    if path == "/":
        return None
    drive = DRIVE_RE.match(path)
    if drive and path.rstrip("/") == f"/{drive.group(1)}:":
        return "/"
    parent = posixpath.dirname(path.rstrip("/")) or "/"
    if re.fullmatch(r"/[A-Za-z]:", parent):
        parent += "/"
    return parent


def _fold(path: str) -> str:
    """Windows paths compare case-insensitively."""
    return path.lower() if DRIVE_RE.match(path) else path


def same_path(a: str, b: str) -> bool:
    return _fold(a.rstrip("/") or "/") == _fold(b.rstrip("/") or "/")


def is_inside(path: str, ancestor: str) -> bool:
    ancestor = _fold(ancestor.rstrip("/") + "/")
    return _fold(path.rstrip("/") + "/").startswith(ancestor)


def is_hidden(name: str, windows: bool) -> bool:
    return name.startswith(".") or (windows and (name.lower() in WINDOWS_HIDDEN or name.lower().startswith("ntuser.")))


def windows_name_problem(name: str) -> Optional[str]:
    """Why Windows would refuse this file name, or None."""
    if WINDOWS_BAD_CHARS.search(name):
        return 'contains a character Windows doesn\'t allow (< > : " \\ | ? *)'
    if name.endswith((" ", ".")):
        return "ends with a space or dot, which Windows doesn't allow"
    if WINDOWS_RESERVED.match(name):
        return "is a reserved name on Windows"
    return None


def check_name(fs: "FileSystem", path: str) -> None:
    name = posixpath.basename(path.rstrip("/"))
    if fs.windows and name:
        problem = windows_name_problem(name)
        if problem:
            raise FileError(f"\"{name}\" {problem}.")


def _mode_string(mode: Optional[int]) -> Optional[str]:
    return stat.filemode(mode) if mode is not None else None


def _kind(mode: Optional[int]) -> str:
    if mode is None:
        return "file"
    if stat.S_ISLNK(mode):
        return "link"
    if stat.S_ISDIR(mode):
        return "dir"
    if stat.S_ISREG(mode):
        return "file"
    return "other"


def _iso(ts: Optional[float]) -> Optional[str]:
    if ts is None:
        return None
    try:
        return datetime.fromtimestamp(ts, timezone.utc).isoformat()
    except (OverflowError, OSError, ValueError):
        return None


@dataclass
class Stat:
    mode: Optional[int]
    size: int = 0
    mtime: Optional[float] = None
    uid: Optional[int] = None
    gid: Optional[int] = None

    @property
    def kind(self) -> str:
        return _kind(self.mode)


# ---------------------------------------------------------------------------
# Filesystems
# ---------------------------------------------------------------------------

class FileSystem:
    """What the file manager needs from a node. Errors are OSError subclasses
    (FileNotFoundError, PermissionError, FileExistsError...)."""

    windows = False
    as_root = False

    def home(self) -> str:
        raise NotImplementedError

    def normalize(self, path: str) -> str:
        raise NotImplementedError

    def lstat(self, path: str) -> Stat:
        raise NotImplementedError

    def stat(self, path: str) -> Stat:
        raise NotImplementedError

    def listdir(self, path: str) -> List[Tuple[str, Stat]]:
        raise NotImplementedError

    def open_read(self, path: str) -> BinaryIO:
        raise NotImplementedError

    def open_write(self, path: str) -> BinaryIO:
        raise NotImplementedError

    def mkdir(self, path: str) -> None:
        raise NotImplementedError

    def rename(self, src: str, dst: str) -> None:
        raise NotImplementedError

    def remove(self, path: str) -> None:
        raise NotImplementedError

    def rmdir(self, path: str) -> None:
        raise NotImplementedError

    def readlink(self, path: str) -> str:
        raise NotImplementedError

    def symlink(self, target: str, path: str) -> None:
        raise NotImplementedError

    def chmod(self, path: str, mode: int) -> None:
        raise NotImplementedError

    def chown(self, path: str, uid: int, gid: int) -> None:
        raise NotImplementedError

    def utime(self, path: str, mtime: float) -> None:
        raise NotImplementedError

    def roots(self) -> List[FileRoot]:
        roots = [FileRoot(label="Home", path=self.home())]
        if self.windows:
            roots += [FileRoot(label=f"{d}:", path=f"/{d}:/") for d in self.drives()]
        else:
            roots.append(FileRoot(label="/", path="/"))
        return roots

    def drives(self) -> List[str]:
        return []

    def exists(self, path: str) -> bool:
        try:
            self.lstat(path)
            return True
        except FileNotFoundError:
            return False

    def alive(self) -> bool:
        return True

    def close(self) -> None:
        pass


class LocalFS(FileSystem):
    """The machine running HomeOrch (inside Docker, that's the container's filesystem)."""

    def __init__(self) -> None:
        self.windows = os.name == "nt"
        self.as_root = hasattr(os, "geteuid") and os.geteuid() == 0

    def _native(self, path: str) -> str:
        if self.windows:
            drive = DRIVE_RE.match(path)
            if drive:
                return f"{drive.group(1)}:\\" + path[drive.end():].replace("/", "\\")
        return os.path.expanduser(path) if path.startswith("~") else path

    def _api(self, native: str) -> str:
        return clean_path(native) if self.windows else native

    def home(self) -> str:
        return self._api(os.path.expanduser("~"))

    def normalize(self, path: str) -> str:
        if path == "/" and self.windows:
            return "/"
        native = self._native(path)
        if not os.path.isabs(native):
            native = os.path.join(os.path.expanduser("~"), native)
        native = os.path.abspath(native)
        if not os.path.lexists(native):
            raise FileNotFoundError(errno.ENOENT, "No such file or directory", path)
        return self._api(native)

    @staticmethod
    def _stat(st: os.stat_result) -> Stat:
        return Stat(mode=st.st_mode, size=st.st_size, mtime=st.st_mtime,
                    uid=getattr(st, "st_uid", None), gid=getattr(st, "st_gid", None))

    def lstat(self, path: str) -> Stat:
        return self._stat(os.lstat(self._native(path)))

    def stat(self, path: str) -> Stat:
        return self._stat(os.stat(self._native(path)))

    def listdir(self, path: str) -> List[Tuple[str, Stat]]:
        if self.windows and path == "/":
            return [(f"{d}:", Stat(mode=stat.S_IFDIR | 0o755)) for d in self.drives()]
        out = []
        with os.scandir(self._native(path)) as it:
            for e in it:
                try:
                    out.append((e.name, self._stat(e.stat(follow_symlinks=False))))
                except OSError:
                    out.append((e.name, Stat(mode=None)))
        return out

    def drives(self) -> List[str]:
        return [d for d in "ABCDEFGHIJKLMNOPQRSTUVWXYZ" if os.path.exists(f"{d}:\\")] if self.windows else []

    def open_read(self, path: str) -> BinaryIO:
        return open(self._native(path), "rb")

    def open_write(self, path: str) -> BinaryIO:
        return open(self._native(path), "wb")

    def mkdir(self, path: str) -> None:
        os.mkdir(self._native(path))

    def rename(self, src: str, dst: str) -> None:
        os.rename(self._native(src), self._native(dst))

    def remove(self, path: str) -> None:
        os.remove(self._native(path))

    def rmdir(self, path: str) -> None:
        os.rmdir(self._native(path))

    def readlink(self, path: str) -> str:
        return os.readlink(self._native(path))

    def symlink(self, target: str, path: str) -> None:
        os.symlink(target, self._native(path))

    def chmod(self, path: str, mode: int) -> None:
        os.chmod(self._native(path), stat.S_IMODE(mode))

    def chown(self, path: str, uid: int, gid: int) -> None:
        os.chown(self._native(path), uid, gid)

    def utime(self, path: str, mtime: float) -> None:
        os.utime(self._native(path), (mtime, mtime))


class SFTPFS(FileSystem):
    def __init__(self, client: paramiko.SSHClient, sftp: paramiko.SFTPClient, as_root: bool = False):
        self.client = client
        self.sftp = sftp
        self.as_root = as_root
        self._home = sftp.normalize(".")
        self.windows = bool(DRIVE_RE.match(self._home))
        if self.windows:
            self._home = clean_path(self._home)

    def _path(self, path: str) -> str:
        return path

    def home(self) -> str:
        return self._home

    def normalize(self, path: str) -> str:
        if path == "/" or path == ".":
            return "/" if path == "/" else self._home
        if path == "~" or path.startswith("~/"):
            path = path[2:] or "."  # relative to home, like a shell (and LocalFS) would read it
            if path == ".":
                return self._home
        if not path.startswith("/"):
            path = self._home.rstrip("/") + "/" + path
        resolved = self.sftp.normalize(path)
        self.sftp.lstat(resolved)
        return clean_path(resolved) if self.windows else resolved

    @staticmethod
    def _stat(attr: paramiko.SFTPAttributes) -> Stat:
        return Stat(mode=attr.st_mode, size=attr.st_size or 0, mtime=attr.st_mtime,
                    uid=attr.st_uid, gid=attr.st_gid)

    def lstat(self, path: str) -> Stat:
        if self.windows and path == "/":
            return Stat(mode=stat.S_IFDIR | 0o755)
        return self._stat(self.sftp.lstat(path))

    def stat(self, path: str) -> Stat:
        if self.windows and path == "/":
            return Stat(mode=stat.S_IFDIR | 0o755)
        return self._stat(self.sftp.stat(path))

    def listdir(self, path: str) -> List[Tuple[str, Stat]]:
        if self.windows and path == "/":
            return [(f"{d}:", Stat(mode=stat.S_IFDIR | 0o755)) for d in self.drives()]
        return [(a.filename, self._stat(a)) for a in self.sftp.listdir_attr(path)]

    def drives(self) -> List[str]:
        # Recent Win32-OpenSSH lists drives at "/"; older ones need each letter tried.
        try:
            found = [a.filename[0].upper() for a in self.sftp.listdir_attr("/")
                     if re.fullmatch(r"[A-Za-z]:", a.filename or "")]
            if found:
                return sorted(set(found))
        except IOError:
            pass
        found = []
        for d in "CDEFGHIJKLMNOPQRSTUVWXYZ":
            try:
                self.sftp.stat(f"/{d}:/")
                found.append(d)
            except IOError:
                pass
        return found

    def open_read(self, path: str) -> BinaryIO:
        f = self.sftp.open(path, "rb")
        f.prefetch()
        return f  # type: ignore[return-value]

    def open_write(self, path: str) -> BinaryIO:
        f = self.sftp.open(path, "wb")
        f.set_pipelined(True)
        return f  # type: ignore[return-value]

    def mkdir(self, path: str) -> None:
        try:
            self.sftp.mkdir(path)
        except IOError as e:
            # SFTP servers answer a generic "failure" when the folder already exists.
            if not isinstance(e, FileExistsError) and self.exists(path):
                raise FileExistsError(errno.EEXIST, "File exists", path) from e
            raise

    def rename(self, src: str, dst: str) -> None:
        if self.windows:
            self.sftp.rename(src, dst)
        else:
            self.sftp.posix_rename(src, dst)

    def remove(self, path: str) -> None:
        self.sftp.remove(path)

    def rmdir(self, path: str) -> None:
        self.sftp.rmdir(path)

    def readlink(self, path: str) -> str:
        return self.sftp.readlink(path) or ""

    def symlink(self, target: str, path: str) -> None:
        self.sftp.symlink(target, path)

    def chmod(self, path: str, mode: int) -> None:
        self.sftp.chmod(path, stat.S_IMODE(mode))

    def chown(self, path: str, uid: int, gid: int) -> None:
        self.sftp.chown(path, uid, gid)

    def utime(self, path: str, mtime: float) -> None:
        self.sftp.utime(path, (mtime, mtime))

    def alive(self) -> bool:
        transport = self.client.get_transport()
        return bool(transport and transport.is_active() and not self.sftp.sock.closed)

    def close(self) -> None:
        for closer in (self.sftp.close, self.client.close):
            try:
                closer()
            except Exception:
                pass


# ---------------------------------------------------------------------------
# Opening a node, root access
# ---------------------------------------------------------------------------

PROBE_COMMAND = "; ".join([
    'echo "UID=$(id -u)"',
    "S=; for p in " + " ".join(SFTP_SERVER_PATHS) + '; do if [ -x "$p" ]; then S=$p; break; fi; done',
    'echo "SFTP=$S"',
    'if [ -n "$S" ] && [ "$(id -u)" != 0 ] && sudo -n -l "$S" >/dev/null 2>&1; then echo "ROOT=1"; fi',
])


@dataclass
class RootProbe:
    uid: Optional[int] = None
    sftp_server: Optional[str] = None
    sudo_ready: bool = False

    @property
    def status(self) -> str:
        if self.uid == 0:
            return "root"
        if not self.sftp_server:
            return "unsupported"
        return "ready" if self.sudo_ready else "setup"


def parse_probe(output: str) -> RootProbe:
    values: Dict[str, str] = {}
    for line in output.splitlines():
        key, sep, value = line.partition("=")
        if sep and key not in values:
            values[key] = value.strip()
    uid = values.get("UID", "")
    sftp_server = values.get("SFTP") or None
    if sftp_server and sftp_server not in SFTP_SERVER_PATHS:
        sftp_server = None
    return RootProbe(uid=int(uid) if uid.isdigit() else None, sftp_server=sftp_server,
                     sudo_ready=values.get("ROOT") == "1")


def _run(client: paramiko.SSHClient, command: str, timeout: int = 20) -> ex.CommandResult:
    try:
        _, stdout, stderr = client.exec_command(command, timeout=timeout)
        out = stdout.read().decode(errors="replace")
        err = stderr.read().decode(errors="replace")
        return ex.CommandResult(stdout.channel.recv_exit_status(), out, err)
    except Exception as e:
        return ex.CommandResult(124, "", f"Remote command failed: {e}")


def probe_root(client: paramiko.SSHClient) -> RootProbe:
    return parse_probe(_run(client, PROBE_COMMAND).stdout)


def _open_sftp(node: Node, as_root: bool) -> SFTPFS:
    client = ex._connect_ssh(node, settings.ssh_connect_timeout)
    try:
        if not as_root:
            return SFTPFS(client, client.open_sftp())
        p = probe_root(client)
        if p.uid == 0:
            return SFTPFS(client, client.open_sftp(), as_root=True)
        if p.status != "ready":
            raise FileError(f"Root access isn't set up on {node.name}. Use \"Enable root access\" first.", 409)
        transport = client.get_transport()
        assert transport is not None
        channel = transport.open_session()
        channel.exec_command(f"sudo -n {shlex.quote(p.sftp_server or '')}")
        try:
            sftp = paramiko.SFTPClient(channel)
        except Exception as e:
            raise FileError(f"Could not start the SFTP server as root on {node.name}: {e}", 502) from e
        return SFTPFS(client, sftp, as_root=True)
    except BaseException:
        client.close()
        raise


def open_fs(node: Node, as_root: bool = False) -> FileSystem:
    """Opens a filesystem session on the node. Tests replace this function."""
    if node.connection_type == "local":
        return LocalFS()
    return _open_sftp(node, as_root)


def sudoers_rule(user: str, sftp_server: str) -> str:
    if not SSH_USER_RE.match(user):
        raise FileError(f"Unexpected SSH user name: {user!r}")
    if sftp_server not in SFTP_SERVER_PATHS:
        raise FileError(f"Unexpected SFTP server path: {sftp_server!r}")
    return (f"# Managed by HomeOrch: lets {user} start the SFTP server as root for the Files tab.\n"
            f"{user} ALL=(root) NOPASSWD: {sftp_server}\n")


def enable_root(node: Node, sudo_password: Optional[str]) -> str:
    """Installs the sudoers rule. The password is used for this session only."""
    if node.connection_type == "local":
        raise FileError("Root access is only for SSH nodes.")
    client = ex._connect_ssh(node, settings.ssh_connect_timeout)
    try:
        sftp = client.open_sftp()
        if DRIVE_RE.match(sftp.normalize(".")):
            raise FileError("This is a Windows node. An administrator account already has full access over SSH.")
        p = probe_root(client)
        if p.status in ("root", "ready"):
            return p.status
        if not p.sftp_server:
            raise FileError("No sftp-server binary found on the node.")
        res = _run(client, "mktemp -d")
        tmp = res.stdout.strip()
        if not res.ok or not tmp.startswith("/"):
            raise FileError(f"Could not create a temporary directory: {res.stderr.strip()[:300]}")
        qtmp = shlex.quote(tmp)
        try:
            # mktemp -d makes a 0700 directory, so nothing here is readable by other users.
            with sftp.file(f"{tmp}/sudoers", "w") as f:
                f.write(sudoers_rule(node.ssh_user, p.sftp_server))
            script = (f"visudo -cqf {qtmp}/sudoers && "
                      f"install -o root -g root -m 0440 {qtmp}/sudoers {SUDOERS_PATH}")
            if sudo_password:
                with sftp.file(f"{tmp}/pw", "w") as f:
                    sftp.chmod(f"{tmp}/pw", 0o600)
                    f.write(sudo_password + "\n")
                command = f"sudo -S -p '' sh -c {shlex.quote(script)} < {qtmp}/pw"
            else:
                command = f"sudo -n sh -c {shlex.quote(script)}"
            res = _run(client, command, timeout=60)
        finally:
            _run(client, f"rm -rf {qtmp}")
        if not res.ok:
            detail = (res.stderr or res.stdout).strip()[:300]
            if "password" in detail.lower() or "sudo" in detail.lower():
                detail += " (check the sudo password, and that this user may use sudo)"
            raise FileError(f"Setting up root access failed: {detail}")
        p = probe_root(client)
        if p.status != "ready":
            raise FileError(f"The sudoers rule was installed but sudo -n still refuses. Check {SUDOERS_PATH}.")
        logger.info("Files: root access enabled on %s", node.name)
        return p.status
    finally:
        client.close()


def disable_root(node: Node) -> str:
    """Removes the sudoers rule, using the root SFTP session it grants."""
    fs = open_fs(node, as_root=True)
    try:
        if not isinstance(fs, SFTPFS) or not fs.as_root:
            raise FileError("Root access isn't set up on this node.")
        try:
            fs.remove(SUDOERS_PATH)
        except FileNotFoundError:
            raise FileError(f"{SUDOERS_PATH} isn't there; root access comes from the user's own sudo rights.")
        logger.info("Files: root access disabled on %s", node.name)
        return probe_root(fs.client).status
    finally:
        fs.close()


def node_info(node: Node) -> FileNodeInfo:
    fs = acquire(node)
    try:
        status = "unsupported"
        if node.connection_type == "local":
            status = "root" if fs.as_root else "unsupported"
        elif fs.windows:
            status = "windows"
        elif isinstance(fs, SFTPFS):
            status = probe_root(fs.client).status
        return FileNodeInfo(node_id=node.id, home=fs.home(), windows=fs.windows, roots=fs.roots(),
                            root_access=status)
    finally:
        release(node, fs)


# ---------------------------------------------------------------------------
# Session pool: browsing opens one SSH connection, not one per click
# ---------------------------------------------------------------------------

IDLE_SECONDS = 90
_pool: Dict[tuple, List[Tuple[FileSystem, float]]] = {}
_pool_lock = threading.Lock()


def _key(node: Node, as_root: bool) -> tuple:
    return (node.id, as_root, node.connection_type, node.hostname, node.ssh_port, node.ssh_user,
            node.ssh_auth_type, node.ssh_key_path, node.ssh_password)


def _reap(now: float) -> List[FileSystem]:
    stale = []
    for key in list(_pool):
        keep = []
        for fs, used in _pool[key]:
            (keep if now - used < IDLE_SECONDS else stale).append((fs, used))
        _pool[key] = keep
        if not keep:
            del _pool[key]
    return [fs for fs, _ in stale]


def acquire(node: Node, as_root: bool = False) -> FileSystem:
    now = time.monotonic()
    with _pool_lock:
        stale = _reap(now)
        idle = _pool.get(_key(node, as_root), [])
        fs = idle.pop()[0] if idle else None
    for s in stale:
        s.close()
    if fs is not None and fs.alive():
        return fs
    if fs is not None:
        fs.close()
    return open_fs(node, as_root)


def release(node: Node, fs: FileSystem) -> None:
    if not fs.alive():
        fs.close()
        return
    with _pool_lock:
        idle = _pool.setdefault(_key(node, fs.as_root), [])
        if len(idle) < 4:
            idle.append((fs, time.monotonic()))
            return
    fs.close()


def clear_pool() -> None:
    with _pool_lock:
        sessions = [fs for idle in _pool.values() for fs, _ in idle]
        _pool.clear()
    for fs in sessions:
        fs.close()


class Session:
    def __init__(self, node: Node, as_root: bool = False):
        self.node = node
        self.as_root = as_root
        self.fs: Optional[FileSystem] = None

    def __enter__(self) -> FileSystem:
        self.fs = acquire(self.node, self.as_root)
        return self.fs

    def __exit__(self, *exc) -> None:
        if self.fs is not None:
            release(self.node, self.fs)


# ---------------------------------------------------------------------------
# Browsing and single-node operations
# ---------------------------------------------------------------------------

def _entry(fs: FileSystem, directory: str, name: str, st: Stat) -> FileEntry:
    path = "/" + name + "/" if directory == "/" and fs.windows else join(directory, name)
    kind, size, mtime, target_kind = st.kind, st.size, st.mtime, None
    if kind == "link":
        try:
            target = fs.stat(path)
            target_kind = target.kind
            if target_kind == "file":
                size = target.size
        except OSError:
            target_kind = "broken"
    return FileEntry(name=name, path=path, kind=kind, size=size if kind != "dir" else None,
                     modified=_iso(mtime), mode=_mode_string(st.mode) if not fs.windows else None,
                     target_kind=target_kind, hidden=is_hidden(name, fs.windows))


def list_dir(node: Node, path: str, as_root: bool = False) -> dict:
    with Session(node, as_root) as fs:
        resolved = fs.normalize(clean_path(path))
        st = fs.stat(resolved)
        if st.kind != "dir":
            raise NotADirectoryError(errno.ENOTDIR, "Not a folder", resolved)
        entries = [_entry(fs, resolved, name, s) for name, s in fs.listdir(resolved)]
        entries.sort(key=lambda e: (not (e.kind == "dir" or e.target_kind == "dir"), e.name.lower()))
        return {"path": resolved, "parent": parent_of(resolved), "entries": entries, "windows": fs.windows}


def preview(node: Node, path: str, as_root: bool = False) -> dict:
    with Session(node, as_root) as fs:
        path = clean_path(path)
        st = fs.stat(path)
        if st.kind != "file":
            raise FileError("Only files can be previewed.")
        with fs.open_read(path) as f:
            data = f.read(PREVIEW_BYTES + 1)
        truncated = len(data) > PREVIEW_BYTES
        data = data[:PREVIEW_BYTES]
        binary = b"\x00" in data[:8192]
        return {"path": path, "size": st.size, "truncated": truncated, "binary": binary,
                "text": "" if binary else data.decode("utf-8", errors="replace")}


def make_dir(node: Node, path: str, as_root: bool = False) -> str:
    path = clean_path(path)
    with Session(node, as_root) as fs:
        check_name(fs, path)
        fs.mkdir(path)
    logger.info("Files: created folder %s on %s", path, node.name)
    return path


def make_dirs(fs: FileSystem, path: str) -> None:
    if path in ("/", ".") or fs.exists(path):
        return
    parent = parent_of(path)
    if parent and parent != path:
        make_dirs(fs, parent)
    try:
        fs.mkdir(path)
    except FileExistsError:
        pass


def rename(node: Node, src: str, dst: str, as_root: bool = False) -> str:
    src, dst = clean_path(src), clean_path(dst)
    with Session(node, as_root) as fs:
        check_name(fs, dst)
        if not same_path(src, dst) and fs.exists(dst):
            raise FileExistsError(errno.EEXIST, "Something with that name already exists", dst)
        fs.rename(src, dst)
    logger.info("Files: renamed %s to %s on %s", src, dst, node.name)
    return dst


def remove_tree(fs: FileSystem, path: str, stop: Optional[threading.Event] = None) -> int:
    """Deletes a file, link or folder (recursively, without following links). Returns items removed."""
    st = fs.lstat(path)
    if st.kind != "dir":
        fs.remove(path)
        return 1
    count = 0
    for name, child in fs.listdir(path):
        if stop is not None and stop.is_set():
            raise InterruptedError("Cancelled")
        count += remove_tree(fs, join(path, name), stop)
    fs.rmdir(path)
    return count + 1


def delete(node: Node, paths: List[str], as_root: bool = False) -> int:
    paths = [clean_path(p) for p in paths]
    for p in paths:
        if parent_of(p) is None or re.fullmatch(r"/[A-Za-z]:/", p):
            raise FileError(f"Refusing to delete {p}.")
    count = 0
    with Session(node, as_root) as fs:
        for p in paths:
            count += remove_tree(fs, p)
    logger.info("Files: deleted %s on %s (%d items)", ", ".join(paths), node.name, count)
    return count


# ---------------------------------------------------------------------------
# Download (a file, or a folder as a zip)
# ---------------------------------------------------------------------------

class _ZipSink(io.RawIOBase):
    def __init__(self) -> None:
        self.chunks: List[bytes] = []
        self.size = 0

    def writable(self) -> bool:
        return True

    def write(self, b) -> int:  # type: ignore[override]
        data = bytes(b)
        self.chunks.append(data)
        self.size += len(data)
        return len(data)

    def take(self) -> bytes:
        data = b"".join(self.chunks)
        self.chunks.clear()
        return data


def download_target(node: Node, path: str, as_root: bool = False) -> Tuple[str, Stat]:
    with Session(node, as_root) as fs:
        path = clean_path(path)
        st = fs.stat(path)
        if st.kind not in ("file", "dir"):
            raise FileError("Only files and folders can be downloaded.")
        return path, st


def iter_file(node: Node, path: str, as_root: bool = False) -> Iterator[bytes]:
    with Session(node, as_root) as fs:
        with fs.open_read(path) as f:
            while True:
                chunk = f.read(CHUNK)
                if not chunk:
                    return
                yield chunk


def iter_zip(node: Node, path: str, as_root: bool = False) -> Iterator[bytes]:
    """Streams a folder as a zip. Links are skipped, unreadable files are listed in
    _HOMEORCH_ERRORS.txt inside the archive."""
    base = posixpath.basename(path.rstrip("/")) or "files"
    sink = _ZipSink()
    errors: List[str] = []
    with Session(node, as_root) as fs, zipfile.ZipFile(sink, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as zf:
        def walk(directory: str, rel: str) -> Iterator[bytes]:
            try:
                children = fs.listdir(directory)
            except OSError as e:
                errors.append(f"{rel}/: {e}")
                return
            if not children:
                zf.writestr(zipfile.ZipInfo(rel + "/"), b"")
            for name, st in sorted(children, key=lambda c: c[0]):
                child, child_rel = join(directory, name), f"{rel}/{name}"
                if st.kind == "dir":
                    yield from walk(child, child_rel)
                elif st.kind == "file":
                    info = zipfile.ZipInfo(child_rel, _zip_time(st.mtime))
                    info.compress_type = zipfile.ZIP_DEFLATED
                    if st.mode is not None:
                        info.external_attr = (stat.S_IMODE(st.mode) | stat.S_IFREG) << 16
                    try:
                        with fs.open_read(child) as src, zf.open(info, "w", force_zip64=True) as dst:
                            while True:
                                chunk = src.read(CHUNK)
                                if not chunk:
                                    break
                                dst.write(chunk)
                                if sink.size >= CHUNK:
                                    yield sink.take()
                                    sink.size = 0
                    except OSError as e:
                        errors.append(f"{child_rel}: {e}")
                    yield sink.take()
                    sink.size = 0

        yield from walk(path, base)
        if errors:
            zf.writestr(f"{base}/_HOMEORCH_ERRORS.txt", "Could not read:\n" + "\n".join(errors) + "\n")
    yield sink.take()


def _zip_time(mtime: Optional[float]) -> tuple:
    t = time.localtime(mtime if mtime and mtime > 315532800 else 315532800)  # zip can't go before 1980
    return t[:6]


# ---------------------------------------------------------------------------
# Upload (one file per request, body streamed)
# ---------------------------------------------------------------------------

@dataclass
class Upload:
    node: Node
    fs: FileSystem
    path: str
    part: str
    handle: BinaryIO
    previous: Optional[Stat]


def begin_upload(node: Node, path: str, overwrite: bool, mkdirs: bool, as_root: bool = False) -> Upload:
    path = clean_path(path)
    parent = parent_of(path)
    if not parent:
        raise FileError("Invalid destination.")
    name = posixpath.basename(path)
    join(parent, name)  # validates the name
    fs = acquire(node, as_root)
    try:
        check_name(fs, path)
        previous = None
        try:
            previous = fs.stat(path)
        except FileNotFoundError:
            pass
        if previous is not None:
            if previous.kind == "dir":
                raise IsADirectoryError(errno.EISDIR, "A folder with that name exists", path)
            if not overwrite:
                raise FileExistsError(errno.EEXIST, "A file with that name already exists", path)
        if mkdirs:
            make_dirs(fs, parent)
        part = join(parent, f".{name}{PART_SUFFIX}")
        return Upload(node, fs, path, part, fs.open_write(part), previous)
    except BaseException:
        release(node, fs)
        raise


def finish_upload(up: Upload) -> None:
    try:
        up.handle.close()
        if up.previous is not None:
            if up.previous.mode is not None and not up.fs.windows:
                _quietly(up.fs.chmod, up.part, up.previous.mode)
            if up.fs.as_root and up.previous.uid is not None and up.previous.gid is not None:
                _quietly(up.fs.chown, up.part, up.previous.uid, up.previous.gid)
            if up.fs.windows:
                up.fs.remove(up.path)
        up.fs.rename(up.part, up.path)
        logger.info("Files: uploaded %s to %s", up.path, up.node.name)
    finally:
        release(up.node, up.fs)


def abort_upload(up: Upload) -> None:
    try:
        _quietly(up.handle.close)
        _quietly(up.fs.remove, up.part)
    finally:
        release(up.node, up.fs)


def _quietly(fn: Callable, *args) -> None:
    try:
        fn(*args)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Transfers between nodes (and copies / moves within one)
# ---------------------------------------------------------------------------

@dataclass
class _Item:
    src: str
    rel: str
    kind: str
    size: int
    mode: Optional[int]
    mtime: Optional[float]


@dataclass
class ActiveTransfer:
    transfer: FileTransfer
    stop: threading.Event = field(default_factory=threading.Event)


_transfers: Dict[str, ActiveTransfer] = {}
_transfers_lock = threading.Lock()
KEEP_TRANSFERS = 30


def list_transfers() -> List[FileTransfer]:
    with _transfers_lock:
        items = [a.transfer.model_copy() for a in _transfers.values()]
    return sorted(items, key=lambda t: t.started_at, reverse=True)


def get_transfer(transfer_id: str) -> Optional[ActiveTransfer]:
    with _transfers_lock:
        return _transfers.get(transfer_id)


def cancel_transfer(transfer_id: str) -> bool:
    active = get_transfer(transfer_id)
    if not active or active.transfer.status not in ("scanning", "running"):
        return False
    active.stop.set()
    return True


def clear_finished() -> None:
    with _transfers_lock:
        for tid in [t for t, a in _transfers.items() if a.transfer.status not in ("scanning", "running")]:
            del _transfers[tid]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def start_transfer(req: FileTransferRequest, src_node: Node, dst_node: Node) -> FileTransfer:
    sources = [clean_path(p) for p in req.sources]
    dst_dir = clean_path(req.destination)
    same_node = src_node.id == dst_node.id
    for s in sources:
        if parent_of(s) is None:
            raise FileError(f"Can't copy {s} itself; open it and pick what to copy.")
        if same_node and is_inside(dst_dir, s):
            raise FileError(f"Can't {req.mode} {s} into itself.")
        if same_node and req.mode == "move" and same_path(parent_of(s) or "/", dst_dir):
            raise FileError(f"{posixpath.basename(s)} is already in that folder.")
    names = ", ".join(posixpath.basename(s.rstrip("/")) for s in sources[:3])
    if len(sources) > 3:
        names += f" and {len(sources) - 3} more"
    transfer = FileTransfer(
        id=uuid.uuid4().hex[:12], mode=req.mode, status="scanning", src_node_id=src_node.id,
        src_node_name=src_node.name, dst_node_id=dst_node.id, dst_node_name=dst_node.name,
        sources=sources, destination=dst_dir, on_conflict=req.on_conflict, label=names, started_at=_now(),
        src_as_root=req.src_as_root, dst_as_root=req.dst_as_root,
        targets={clean_path(k): v for k, v in req.targets.items() if clean_path(k) in sources},
    )
    active = ActiveTransfer(transfer)
    with _transfers_lock:
        finished = sorted((a for a in _transfers.values() if a.transfer.status not in ("scanning", "running")),
                          key=lambda a: a.transfer.started_at)
        for old in finished[:max(0, len(_transfers) + 1 - KEEP_TRANSFERS)]:
            del _transfers[old.transfer.id]
        _transfers[transfer.id] = active
    threading.Thread(target=_run_transfer, args=(active, src_node, dst_node, req.src_as_root, req.dst_as_root),
                     daemon=True, name=f"files-transfer-{transfer.id}").start()
    return transfer.model_copy()


def retry_request(t: FileTransfer) -> FileTransferRequest:
    """The request that would run a finished transfer again (for its leftovers: done files are skipped)."""
    return FileTransferRequest(src_node_id=t.src_node_id, sources=t.sources, dst_node_id=t.dst_node_id,
                               destination=t.destination, mode=t.mode, targets=dict(t.targets),
                               on_conflict="skip" if t.on_conflict == "rename" else t.on_conflict,
                               src_as_root=t.src_as_root, dst_as_root=t.dst_as_root)


def _scan(fs: FileSystem, src: str, rel: str, items: List[_Item], stop: threading.Event) -> None:
    if stop.is_set():
        raise InterruptedError("Cancelled")
    st = fs.lstat(src)
    items.append(_Item(src, rel, st.kind, st.size if st.kind == "file" else 0, st.mode, st.mtime))
    if st.kind == "dir":
        for name, _ in sorted(fs.listdir(src)):
            _scan(fs, join(src, name), f"{rel}/{name}", items, stop)


def _name_key(fs: FileSystem, name: str) -> str:
    """Names that clash on this filesystem get the same key (Windows ignores case)."""
    return name.lower() if fs.windows else name


def _copy_name(fs: FileSystem, directory: str, name: str, taken: frozenset = frozenset()) -> str:
    """A free "name (copy)" in the folder, also avoiding names this transfer already gave out
    (``taken`` holds their ``_name_key``)."""
    stem, ext = posixpath.splitext(name)
    if name.startswith(".") and not ext:
        stem, ext = name, ""
    for n in range(1, 1000):
        candidate = f"{stem} (copy){ext}" if n == 1 else f"{stem} (copy {n}){ext}"
        if _name_key(fs, candidate) not in taken and not fs.exists(join(directory, candidate)):
            return candidate
    raise FileError("Too many copies already.")


def _dst_path(dst_dir: str, rel: str) -> str:
    path = dst_dir
    for part in rel.split("/"):
        path = join(path, part)
    return path


def _run_transfer(active: ActiveTransfer, src_node: Node, dst_node: Node, src_root: bool, dst_root: bool) -> None:
    t, stop = active.transfer, active.stop
    src_fs: Optional[FileSystem] = None
    dst_fs: Optional[FileSystem] = None
    try:
        src_fs = open_fs(src_node, src_root)
        same = src_node.id == dst_node.id and src_root == dst_root
        dst_fs = src_fs if same else open_fs(dst_node, dst_root)
        if dst_fs.windows and t.destination == "/":
            raise FileError("Open a drive or folder to copy into.")
        if dst_fs.stat(t.destination).kind != "dir":
            raise FileError(f"{t.destination} is not a folder.")

        # A move within one node is a rename, when the filesystem allows it.
        if same and t.mode == "move":
            remaining = []
            for s in t.sources:
                target = join(t.destination, t.targets.get(s) or posixpath.basename(s.rstrip("/")))
                if dst_fs.exists(target):
                    remaining.append(s)
                    continue
                try:
                    dst_fs.rename(s, target)
                    t.files_done += 1
                except OSError:
                    remaining.append(s)
            if not remaining:
                t.status = "done"
                return
            t.sources = remaining

        items: List[_Item] = []
        roots: Dict[str, str] = {}
        taken: set = set()  # top-level names given out, so two sources never land on one name
        for s in t.sources:
            name = t.targets.get(s) or posixpath.basename(s.rstrip("/"))
            same_folder = same and same_path(parent_of(s) or "/", t.destination)
            if s not in t.targets and ((same_folder and t.mode == "copy") or _name_key(dst_fs, name) in taken or (
                    t.on_conflict == "rename" and dst_fs.exists(join(t.destination, name)))):
                name = _copy_name(dst_fs, t.destination, name, frozenset(taken))
            taken.add(_name_key(dst_fs, name))
            t.targets[s] = name
            before = len(items)
            try:
                _scan(src_fs, s, name, items, stop)
            except InterruptedError:
                raise
            except OSError as e:
                del items[before:]  # all of a source or none of it
                _error(t, f"{s}: {_reason(e)}")
                continue
            roots[name] = s
        if not items:
            raise FileError("Nothing was copied.")
        t.files_total = sum(1 for i in items if i.kind != "dir")
        t.bytes_total = sum(i.size for i in items)
        t.status = "running"

        copied: set = set()  # indexes into items
        for index, item in enumerate(items):
            if stop.is_set():
                raise InterruptedError("Cancelled")
            dst = _dst_path(t.destination, item.rel)
            t.current = item.rel
            try:
                if _copy_item(src_fs, dst_fs, item, dst, t, stop):
                    copied.add(index)
            except InterruptedError:
                raise
            except (OSError, FileError) as e:
                _error(t, f"{item.rel}: {_reason(e)}")
        t.current = None

        if t.mode == "move":
            _remove_moved(src_fs, items, copied, roots, t, stop)
        t.status = "done_with_errors" if t.errors else "done"
    except InterruptedError:
        t.status = "cancelled"
    except Exception as e:  # noqa: BLE001 - reported on the transfer
        t.status = "failed"
        _error(t, _reason(e))
        logger.warning("Files: transfer %s failed: %s", t.id, e)
    finally:
        t.current = None
        t.finished_at = _now()
        for fs in {id(f): f for f in (src_fs, dst_fs) if f is not None}.values():
            fs.close()
        logger.info("Files: %s %s from %s to %s:%s -> %s", t.mode, t.label, t.src_node_name,
                    t.dst_node_name, t.destination, t.status)


def _remove_moved(fs: FileSystem, items: List[_Item], copied: set, roots: Dict[str, str], t: FileTransfer,
                  stop: threading.Event) -> None:
    """Deletes what a move copied, deepest first. Anything skipped or not copied stays,
    and so do the folders holding it."""
    kept: set = set()  # rels left behind, with every folder above them

    def keep(rel: str) -> None:
        while rel and rel not in kept:
            kept.add(rel)
            rel = rel.rpartition("/")[0]

    for index in range(len(items) - 1, -1, -1):
        item = items[index]
        if stop.is_set():
            raise InterruptedError("Cancelled")
        if item.rel in kept or index not in copied:
            keep(item.rel)
            continue
        try:
            if item.kind == "dir":
                fs.rmdir(item.src)
            else:
                fs.remove(item.src)
        except OSError as e:
            keep(item.rel)
            _error(t, f"Copied, but couldn't remove {item.src}: {_reason(e)}")
    for name, src in roots.items():
        if name in kept:
            _error(t, f"Kept {src} on {t.src_node_name}: parts of it were skipped or not copied.")


def _error(t: FileTransfer, message: str) -> None:
    if len(t.errors) < 50:
        t.errors.append(message)


def _reason(e: Exception) -> str:
    if isinstance(e, FileError):
        return e.detail
    if isinstance(e, PermissionError):
        return "permission denied"
    if isinstance(e, FileNotFoundError):
        return "not found"
    if isinstance(e, OSError) and e.strerror:
        return e.strerror
    return str(e) or e.__class__.__name__


def _copy_item(src_fs: FileSystem, dst_fs: FileSystem, item: _Item, dst: str, t: FileTransfer,
               stop: threading.Event) -> bool:
    """Copies one scanned item. Returns False when it was skipped."""
    if dst_fs.windows:
        problem = windows_name_problem(posixpath.basename(item.rel))
        if problem:
            if item.kind != "dir":
                t.files_done += 1
                t.bytes_done += item.size
            raise FileError(f"the name {problem}")
    if item.kind == "dir":
        try:
            dst_fs.mkdir(dst)
        except FileExistsError:
            if dst_fs.stat(dst).kind != "dir":
                raise FileError("a file with that name is in the way")
        return True
    if item.kind == "link":
        t.files_done += 1
        if dst_fs.windows or src_fs.windows:
            t.skipped += 1
            return False
        if dst_fs.exists(dst):
            if t.on_conflict == "skip":
                t.skipped += 1
                return False
            dst_fs.remove(dst)
        dst_fs.symlink(src_fs.readlink(item.src), dst)
        return True
    if item.kind != "file":
        t.files_done += 1
        t.skipped += 1
        return False

    existing: Optional[Stat] = None
    try:
        existing = dst_fs.stat(dst)
    except FileNotFoundError:
        pass
    if existing is not None:
        if existing.kind == "dir":
            raise FileError("a folder with that name is in the way")
        if t.on_conflict == "rename":
            # Inside a copied folder this only happens when two source names clash on the
            # destination (A.txt and a.txt going to Windows): keep both here too.
            folder = parent_of(dst) or "/"
            dst, existing = join(folder, _copy_name(dst_fs, folder, posixpath.basename(dst))), None
        elif t.on_conflict != "overwrite":
            t.files_done += 1
            t.skipped += 1
            t.bytes_done += item.size
            return False

    part = join(parent_of(dst) or "/", f".{posixpath.basename(dst)}{PART_SUFFIX}")
    done = 0
    try:
        with src_fs.open_read(item.src) as src, dst_fs.open_write(part) as out:
            while True:
                if stop.is_set():
                    raise InterruptedError("Cancelled")
                chunk = src.read(CHUNK)
                if not chunk:
                    break
                out.write(chunk)
                done += len(chunk)
                t.bytes_done += len(chunk)
        if item.mode is not None and not dst_fs.windows and not src_fs.windows:
            _quietly(dst_fs.chmod, part, item.mode)
        if item.mtime:
            _quietly(dst_fs.utime, part, item.mtime)
        if existing is not None:
            dst_fs.remove(dst)
        dst_fs.rename(part, dst)
    except BaseException:
        t.bytes_done -= done
        _quietly(dst_fs.remove, part)
        raise
    t.bytes_done += item.size - done  # the file may have changed size since the scan
    t.files_done += 1
    return True

"""
OS package updates on Linux nodes (apt, dnf, pacman).

Checks run as the node's SSH user and need no root. Installing updates and rebooting go
through a small root-owned helper (``homeorch-update.sh``, installed as ``HELPER_PATH``)
that the SSH user may run with ``sudo -n`` thanks to a one-line sudoers rule. The rule
names only that file, so HomeOrch never holds general root access to a node.

All functions here are blocking; call them from a worker thread.
"""
import re
import shlex
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Set

from app.models import PACKAGE_NAME_PATTERN, Node, PackageUpdate
from app.services import executor as ex

HELPER_PATH = "/usr/local/sbin/homeorch-update"
SUDOERS_PATH = "/etc/sudoers.d/homeorch-update"
HELPER_SCRIPT = (Path(__file__).with_name("homeorch-update.sh")).read_text()
HELPER_VERSION = int(re.search(r"^VERSION=(\d+)$", HELPER_SCRIPT, re.M).group(1))

PKG_MANAGERS = {"apt-get": "apt", "dnf": "dnf", "pacman": "pacman"}
SSH_USER_RE = re.compile(r"^[a-z_][a-z0-9_.-]{0,31}$")
PACKAGE_RE = re.compile(PACKAGE_NAME_PATTERN)

MIN_FREE_ROOT_KB = 1024 * 1024   # 1 GB on /
MIN_FREE_BOOT_KB = 100 * 1024    # 100 MB on /boot (often a small partition)
PACKAGE_MANAGER_PROCS = "apt|apt-get|dpkg|unattended-upgr|dnf|yum|rpm|pacman"
REFRESH_TIMEOUT = 300
APPLY_TIMEOUT = 3600
REBOOT_TIMEOUT = 600
REBOOT_POLL = 10

# Tests replace this to skip the waits around a reboot.
sleep = time.sleep


class UpdateError(Exception):
    pass


# ---------------------------------------------------------------------------
# Probe: package manager, OS, helper
# ---------------------------------------------------------------------------

PROBE_COMMAND = "; ".join([
    'echo "UID=$(id -u)"',
    "for pm in apt-get dnf pacman; do if command -v $pm >/dev/null 2>&1; then echo \"PM=$pm\"; break; fi; done",
    '(. /etc/os-release 2>/dev/null; echo "OS=$PRETTY_NAME")',
    'echo "KERNEL=$(uname -r)"',
    'echo "BOOT=$(cat /proc/sys/kernel/random/boot_id 2>/dev/null)"',
    f'echo "HELPER=$(sed -n \'s/^VERSION=//p\' {HELPER_PATH} 2>/dev/null)"',
    f'if [ "$(id -u)" = 0 ]; then echo "RUNS=$({HELPER_PATH} version 2>/dev/null)"; '
    f'else echo "RUNS=$(sudo -n {HELPER_PATH} version 2>/dev/null)"; fi',
])


@dataclass
class Probe:
    uid: Optional[int] = None
    pkg_manager: Optional[str] = None
    os_release: Optional[str] = None
    kernel: Optional[str] = None
    boot_id: Optional[str] = None
    helper_version: Optional[int] = None
    helper_ready: bool = False

    @property
    def sudo(self) -> str:
        return "" if self.uid == 0 else "sudo -n "

    @property
    def helper(self) -> str:
        return f"{self.sudo}{HELPER_PATH}"


def _int(value: Optional[str]) -> Optional[int]:
    return int(value) if value and value.isdigit() else None


def parse_probe(output: str) -> Probe:
    values: Dict[str, str] = {}
    for line in output.splitlines():
        key, sep, value = line.partition("=")
        if sep and key not in values:
            values[key] = value.strip()
    return Probe(
        uid=_int(values.get("UID")),
        pkg_manager=PKG_MANAGERS.get(values.get("PM", "")),
        os_release=values.get("OS") or None,
        kernel=values.get("KERNEL") or None,
        boot_id=values.get("BOOT") or None,
        helper_version=_int(values.get("HELPER")),
        helper_ready=bool(_int(values.get("RUNS"))),
    )


def probe(executor: ex.Executor) -> Probe:
    res = executor.run(PROBE_COMMAND)
    if not res.ok and "UID=" not in res.stdout:
        raise UpdateError(f"Could not inspect the node: {(res.stderr or res.stdout).strip()[:300]}")
    return parse_probe(res.stdout)


# ---------------------------------------------------------------------------
# Parsers for each package manager's list of pending updates
# ---------------------------------------------------------------------------

APT_LINE_RE = re.compile(r"^([^/\s]+)/(\S+)\s+(\S+)\s+\S+(?:\s+\[upgradable from: ([^\]]+)\])?")


def parse_apt_upgradable(output: str) -> List[PackageUpdate]:
    """``apt list --upgradable``: ``openssl/jammy-updates,jammy-security 3.0.2-0ubuntu1.15 amd64 [upgradable from: ...]``"""
    packages = []
    for line in output.splitlines():
        m = APT_LINE_RE.match(line.strip())
        if not m:
            continue
        origins = m.group(2).split(",")
        packages.append(PackageUpdate(
            name=m.group(1),
            new_version=m.group(3),
            current_version=m.group(4),
            repo=origins[0],
            security=any("security" in o for o in origins),
        ))
    return packages


def _strip_arch(name_arch: str) -> str:
    return name_arch.rsplit(".", 1)[0] if "." in name_arch else name_arch


def parse_dnf_check_update(output: str, security_output: str = "") -> List[PackageUpdate]:
    """``dnf -q check-update``: ``name.arch  version  repo`` (long names wrap onto the next line)."""
    security = parse_dnf_security(security_output)
    packages = []
    carry: List[str] = []
    for line in output.splitlines():
        if line.strip().lower().startswith(("obsoleting", "security:")):
            break
        parts = carry + line.split()
        if not parts:
            continue
        if len(parts) < 3:
            carry = parts
            continue
        carry = []
        name = _strip_arch(parts[0])
        packages.append(PackageUpdate(name=name, new_version=parts[1], repo=parts[2], security=name in security))
    return packages


def parse_dnf_security(output: str) -> Set[str]:
    """``dnf updateinfo list --security --updates``: ``FEDORA-2024-1a2b  Important/Sec.  openssl-libs-1:3.1.1-4.fc39.x86_64``"""
    names = set()
    for line in output.splitlines():
        parts = line.split()
        if len(parts) >= 3 and "sec" in parts[1].lower():
            nevra = _strip_arch(parts[-1])
            pieces = nevra.rsplit("-", 2)
            if len(pieces) == 3:
                names.add(pieces[0])
    return names


def parse_checkupdates(output: str, vulnerable: Optional[Set[str]] = None) -> List[PackageUpdate]:
    """pacman-contrib ``checkupdates``: ``linux 6.6.1.arch1-1 -> 6.6.2.arch1-1``"""
    vulnerable = vulnerable or set()
    packages = []
    for line in output.splitlines():
        parts = line.split()
        if len(parts) == 4 and parts[2] == "->":
            packages.append(PackageUpdate(name=parts[0], current_version=parts[1], new_version=parts[3],
                                          security=parts[0] in vulnerable))
    return packages


# ---------------------------------------------------------------------------
# Check
# ---------------------------------------------------------------------------

@dataclass
class CheckResult:
    probe: Probe
    packages: List[PackageUpdate] = field(default_factory=list)
    reboot_required: bool = False
    warnings: List[str] = field(default_factory=list)


def _list_updates(executor: ex.Executor, pm: str) -> List[PackageUpdate]:
    if pm == "apt":
        res = executor.run("apt list --upgradable 2>/dev/null", timeout=REFRESH_TIMEOUT)
        if not res.ok:
            raise UpdateError(f"apt list failed: {res.stderr.strip()[:300]}")
        return parse_apt_upgradable(res.stdout)
    if pm == "dnf":
        res = executor.run("dnf -q check-update", timeout=REFRESH_TIMEOUT)
        if res.exit_code not in (0, 100):
            raise UpdateError(f"dnf check-update failed: {(res.stderr or res.stdout).strip()[:300]}")
        sec = executor.run("dnf -q updateinfo list --security --updates 2>/dev/null", timeout=REFRESH_TIMEOUT)
        return parse_dnf_check_update(res.stdout, sec.stdout if sec.ok else "")
    if pm == "pacman":
        res = executor.run("checkupdates", timeout=REFRESH_TIMEOUT)
        if res.exit_code == 127:
            raise UpdateError("checkupdates is missing. Install pacman-contrib on the node.")
        if res.exit_code not in (0, 2):  # 2 = no updates
            raise UpdateError(f"checkupdates failed: {(res.stderr or res.stdout).strip()[:300]}")
        audit = executor.run("command -v arch-audit >/dev/null 2>&1 && arch-audit -u -q")
        vulnerable = set(audit.stdout.split()) if audit.ok else set()
        return parse_checkupdates(res.stdout, vulnerable)
    raise UpdateError(f"Unsupported package manager: {pm}")


def _reboot_required(executor: ex.Executor, pm: str) -> bool:
    if pm == "apt":
        command = "test -f /var/run/reboot-required"
        return executor.run(command).exit_code == 0
    if pm == "dnf":
        # Exit code 1 means a reboot is needed; anything else (incl. a missing plugin) is treated as no.
        return executor.run("dnf -q needs-restarting -r >/dev/null 2>&1").exit_code == 1
    # pacman replaces the running kernel's modules, so a missing module dir means the kernel changed.
    return executor.run('test -d "/usr/lib/modules/$(uname -r)"').exit_code != 0


def _refresh(executor: ex.Executor, p: Probe) -> Optional[str]:
    """Refreshes package metadata through the helper. Returns a warning when it can't."""
    if not p.helper_ready:
        return "Package lists come from the node's cache; prepare the node for updates to refresh them."
    res = executor.run(f"{p.helper} refresh", timeout=REFRESH_TIMEOUT)
    if not res.ok:
        return f"Refreshing package lists failed: {(res.stderr or res.stdout).strip()[-300:]}"
    return None


def check_node(node: Node) -> CheckResult:
    with ex.get_executor(node, timeout=10) as executor:
        p = probe(executor)
        if not p.pkg_manager:
            raise UpdateError("No supported package manager found (apt, dnf or pacman).")
        result = CheckResult(probe=p)
        warning = _refresh(executor, p)
        if warning:
            result.warnings.append(warning)
        result.packages = _list_updates(executor, p.pkg_manager)
        result.reboot_required = _reboot_required(executor, p.pkg_manager)
    return result


# ---------------------------------------------------------------------------
# Prepare: install the helper and its sudoers rule
# ---------------------------------------------------------------------------

def sudoers_rule(user: str) -> str:
    if not SSH_USER_RE.match(user):
        raise UpdateError(f"Unexpected SSH user name: {user!r}")
    return (f"# Managed by HomeOrch: lets {user} run the OS update helper as root, nothing else.\n"
            f"{user} ALL=(root) NOPASSWD: {HELPER_PATH}\n")


def prepare_node(node: Node, sudo_password: Optional[str]) -> Probe:
    """Installs the helper and the sudoers rule. The password is used for this session only."""
    with ex.get_executor(node, timeout=10) as executor:
        p = probe(executor)
        if not p.pkg_manager:
            raise UpdateError("No supported package manager found (apt, dnf or pacman).")
        rule = sudoers_rule(node.ssh_user) if p.uid != 0 else None

        res = executor.run("mktemp -d")
        tmp = res.stdout.strip()
        if not res.ok or not tmp.startswith("/"):
            raise UpdateError(f"Could not create a temporary directory: {res.stderr.strip()[:300]}")
        qtmp = shlex.quote(tmp)
        try:
            # mktemp -d makes a 0700 directory, so nothing here is readable by other users.
            executor.write_file(f"{tmp}/homeorch-update", HELPER_SCRIPT, mode=0o755)
            steps = [f"install -o root -g root -m 0755 {qtmp}/homeorch-update {HELPER_PATH}"]
            if rule:
                executor.write_file(f"{tmp}/sudoers", rule, mode=0o440)
                steps += [f"visudo -cqf {qtmp}/sudoers",
                          f"install -o root -g root -m 0440 {qtmp}/sudoers {SUDOERS_PATH}"]
            script = " && ".join(steps)
            if p.uid == 0:
                command = script
            elif sudo_password:
                executor.write_file(f"{tmp}/pw", sudo_password + "\n", mode=0o600)
                command = f"sudo -S -p '' sh -c {shlex.quote(script)} < {qtmp}/pw"
            else:
                command = f"sudo -n sh -c {shlex.quote(script)}"
            res = executor.run(command, timeout=60)
        finally:
            executor.run(f"rm -rf {qtmp}")
        if not res.ok:
            detail = (res.stderr or res.stdout).strip()[:300]
            if "password" in detail.lower() or "sudo" in detail.lower():
                detail += " (check the sudo password, and that this user may use sudo)"
            raise UpdateError(f"Installing the update helper failed: {detail}")

        p = probe(executor)
        if not p.helper_ready:
            raise UpdateError("The helper was installed but can't be run with sudo -n. "
                              f"Check {SUDOERS_PATH} on the node.")
        return p


# ---------------------------------------------------------------------------
# Apply and reboot (streamed)
# ---------------------------------------------------------------------------

@dataclass
class RunOutcome:
    success: bool = False
    summary: str = ""
    probe: Optional[Probe] = None
    packages: List[PackageUpdate] = field(default_factory=list)
    reboot_required: bool = False
    rebooted: bool = False
    missing_containers: List[str] = field(default_factory=list)


def _running_containers(executor: ex.Executor) -> Optional[Set[str]]:
    res = executor.run("docker ps --format '{{.Names}}'")
    return set(res.stdout.split()) if res.ok else None


def _preflight(executor: ex.Executor) -> List[str]:
    problems = []
    busy = executor.run(f"pgrep -x '{PACKAGE_MANAGER_PROCS}'")
    if busy.ok and busy.stdout.strip():
        problems.append("Another package manager is running on the node. Try again when it finishes.")
    df = executor.run("df -Pk / /boot 2>/dev/null | awk 'NR>1 {print $6, $4}'")
    for line in df.stdout.splitlines():
        parts = line.split()
        if len(parts) != 2 or not parts[1].isdigit():
            continue
        mount, free_kb = parts[0], int(parts[1])
        minimum = MIN_FREE_BOOT_KB if mount == "/boot" else MIN_FREE_ROOT_KB if mount == "/" else 0
        if free_kb < minimum:
            problems.append(f"Only {free_kb // 1024} MB free on {mount} (need {minimum // 1024} MB).")
    return problems


def _missing_after(executor: ex.Executor, before: Optional[Set[str]], attempts: int = 1) -> List[str]:
    """Containers that ran before the update and don't now (retried while Docker starts them)."""
    if not before:
        return []
    missing: Set[str] = set()
    for attempt in range(attempts):
        now = _running_containers(executor)
        missing = before - (now or set())
        if not missing:
            return []
        if attempt + 1 < attempts:
            sleep(REBOOT_POLL)
    return sorted(missing)


def _reboot_and_wait(node: Node, executor: ex.Executor, p: Probe, before: Optional[Set[str]],
                     outcome: RunOutcome, stop: threading.Event) -> Iterator[str]:
    res = executor.run(f"{p.helper} reboot")
    if not res.ok:
        outcome.summary = f"Reboot failed: {(res.stderr or res.stdout).strip()[:300]}"
        yield f"[ERROR] {outcome.summary}\n"
        return
    yield f"[INFO] Rebooting {node.name}; waiting for it to come back (up to {REBOOT_TIMEOUT // 60} min)...\n"
    executor.close()
    deadline = time.monotonic() + REBOOT_TIMEOUT
    sleep(REBOOT_POLL * 2)
    while True:
        if stop.is_set():
            outcome.summary = "Stopped waiting for the reboot."
            return
        try:
            with ex.get_executor(node, timeout=5) as fresh:
                boot_id = fresh.run("cat /proc/sys/kernel/random/boot_id").stdout.strip()
                if boot_id and boot_id != p.boot_id:
                    outcome.rebooted = True
                    yield f"[INFO] {node.name} is back up.\n"
                    after = _probe_or_none(fresh)
                    if after and after.pkg_manager:
                        outcome.probe = after
                        outcome.reboot_required = _reboot_required(fresh, after.pkg_manager)
                    outcome.missing_containers = _missing_after(fresh, before, attempts=6)
                    return
        except ex.ExecutorError:
            pass
        if time.monotonic() > deadline:
            outcome.summary = f"{node.name} did not come back within {REBOOT_TIMEOUT // 60} minutes."
            yield f"[ERROR] {outcome.summary}\n"
            return
        yield "[INFO] Still waiting...\n"
        sleep(REBOOT_POLL)


def _probe_or_none(executor: ex.Executor) -> Optional[Probe]:
    try:
        return probe(executor)
    except UpdateError:
        return None


def _open(node: Node, outcome: RunOutcome) -> Iterator[str]:
    """Shared start of apply/reboot: connect and check the helper. Yields log lines, returns the pair."""
    try:
        executor = ex.get_executor(node, timeout=10)
    except ex.ExecutorError as e:
        outcome.summary = str(e)
        yield f"[ERROR] {e}\n"
        return None
    try:
        p = probe(executor)
    except UpdateError as e:
        executor.close()
        outcome.summary = str(e)
        yield f"[ERROR] {e}\n"
        return None
    outcome.probe = p
    if not p.pkg_manager or not p.helper_ready:
        executor.close()
        outcome.summary = ("No supported package manager found (apt, dnf or pacman)." if not p.pkg_manager else
                           "The update helper isn't installed. Use 'Prepare for updates' on this node first.")
        yield f"[ERROR] {outcome.summary}\n"
        return None
    return executor, p


def _finish(node: Node, outcome: RunOutcome, applied: bool) -> Iterator[str]:
    parts = []
    if applied:
        parts.append(f"Installed {len(outcome.packages)} update(s)." if outcome.packages else "Already up to date.")
    if outcome.rebooted:
        parts.append("Rebooted.")
    elif outcome.reboot_required:
        parts.append("A reboot is still needed.")
    if outcome.missing_containers:
        parts.append(f"Containers not running any more: {', '.join(outcome.missing_containers)}.")
    outcome.summary = " ".join(parts)
    yield f"\n[SUCCESS] {node.name}: {outcome.summary}\n"


def apply_updates(node: Node, held: List[str], allow_reboot: bool, outcome: RunOutcome,
                  stop: threading.Event, reboot_blocker: Optional[str] = None) -> Iterator[str]:
    """Pre-flight, install all updates except ``held``, verify, and reboot if needed and allowed.

    The last line is "[SUCCESS] ..." or "[ERROR] ..."; ``outcome`` holds the result.
    """
    for name in held:
        if not PACKAGE_RE.match(name):
            raise UpdateError(f"Not a package name: {name!r}")
    yield f"[INFO] Updating {node.name} ({node.hostname})...\n"
    opened = yield from _open(node, outcome)
    if not opened:
        return
    executor, p = opened
    try:
        yield f"[INFO] {p.os_release or 'Linux'}, kernel {p.kernel}, package manager {p.pkg_manager}.\n"
        problems = _preflight(executor)
        if problems:
            outcome.summary = " ".join(problems)
            for problem in problems:
                yield f"[ERROR] {problem}\n"
            return
        before = _running_containers(executor)

        warning = _refresh(executor, p)
        if warning:
            yield f"[WARN] {warning}\n"
        outcome.packages = [pkg for pkg in _list_updates(executor, p.pkg_manager) if pkg.name not in held]
        yield f"[INFO] {len(outcome.packages)} update(s) to install"
        yield (f", holding back {', '.join(held)}.\n" if held else ".\n")

        if outcome.packages:
            command = f"{p.helper} apply {' '.join(shlex.quote(h) for h in held)}".rstrip() + " 2>&1"
            yield f"[EXEC] $ {command}\n\n"
            exit_code = None
            for line in executor.stream(command, stop=stop):
                code = ex.parse_exit_marker(line)
                if code is not None:
                    exit_code = code
                    continue
                yield line
            if exit_code != 0:
                outcome.summary = f"The upgrade exited with code {exit_code}."
                yield f"\n[ERROR] {outcome.summary}\n"
                return

        outcome.reboot_required = _reboot_required(executor, p.pkg_manager)
        outcome.missing_containers = _missing_after(executor, before)
        if outcome.reboot_required:
            if not allow_reboot:
                yield "[INFO] A reboot is needed to finish the update; rebooting is not allowed for this run.\n"
            elif reboot_blocker:
                yield f"[INFO] A reboot is needed but was skipped: {reboot_blocker}\n"
            else:
                yield from _reboot_and_wait(node, executor, p, before, outcome, stop)
                if not outcome.rebooted:
                    return
        outcome.success = True
        yield from _finish(node, outcome, applied=True)
    finally:
        executor.close()


def reboot_node(node: Node, outcome: RunOutcome, stop: threading.Event) -> Iterator[str]:
    yield f"[INFO] Rebooting {node.name} ({node.hostname})...\n"
    opened = yield from _open(node, outcome)
    if not opened:
        return
    executor, p = opened
    try:
        before = _running_containers(executor)
        yield from _reboot_and_wait(node, executor, p, before, outcome, stop)
        if outcome.rebooted:
            outcome.success = True
            yield from _finish(node, outcome, applied=False)
    finally:
        executor.close()

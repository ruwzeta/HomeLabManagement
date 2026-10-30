"""
OS update orchestration: runs checks, installs and reboots in the background, records
them in the history, keeps each node's update state, and tells Home Assistant when
something needs attention.

Installs and reboots keep running when the browser that started them goes away: the
blocking work runs in a worker thread and clients only tail its log, so closing the
tab can never cut an upgrade off half way.
"""
import asyncio
import logging
import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Callable, Dict, Iterator, List, Optional, Set, Tuple

from app import database as db
from app.models import HomeAssistantConfig, Node, NodeUpdateOverview, NodeUpdateState, UpdateRun
from app.services import homeassistant as ha
from app.services import os_updates as osu

logger = logging.getLogger(__name__)

SECURITY_NAG_AFTER = timedelta(days=7)


class UpdateBusyError(Exception):
    pass


def eligibility(node: Node) -> Tuple[bool, Optional[str]]:
    if node.os_type == "windows_wsl":
        return False, "WSL runs inside Windows; update it from Windows."
    if node.os_type == "windows":
        return False, "Windows updates itself through Windows Update."
    if node.connection_type == "local":
        return False, "This is the machine running HomeOrch."
    return True, None


def parse_time(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    parsed = datetime.fromisoformat(value)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


# ---------------------------------------------------------------------------
# State
# ---------------------------------------------------------------------------

def _merge_probe(state: NodeUpdateState, p: Optional[osu.Probe]) -> None:
    if not p:
        return
    state.pkg_manager = p.pkg_manager  # type: ignore[assignment]
    state.os_release = p.os_release
    state.kernel = p.kernel
    state.helper_ready = p.helper_ready
    state.helper_version = p.helper_version


def _merge_packages(state: NodeUpdateState, packages, reboot_required: bool) -> None:
    state.packages = list(packages)
    state.updates_pending = len(state.packages)
    state.security_pending = sum(1 for p in state.packages if p.security)
    state.reboot_required = reboot_required
    if state.security_pending:
        state.security_since = state.security_since or db.now_iso()
    else:
        state.security_since = None
        state.security_notified_at = None


async def overview() -> List[NodeUpdateOverview]:
    rows = []
    for node in await db.get_all_nodes():
        eligible, reason = eligibility(node)
        rows.append(NodeUpdateOverview(
            node_id=node.id, node_name=node.name, hostname=node.hostname, os_type=node.os_type,
            eligible=eligible, reason=reason, busy=is_busy(node.id),
            state=await db.get_update_state(node.id),
        ))
    return rows


def _require_eligible(node: Node) -> None:
    eligible, reason = eligibility(node)
    if not eligible:
        raise osu.UpdateError(reason or "This node can't be updated from HomeOrch.")


# ---------------------------------------------------------------------------
# Home Assistant notifications
# ---------------------------------------------------------------------------

async def notify(title: str, message: str, notification_id: str) -> bool:
    """Posts a persistent notification in Home Assistant when it is configured. Never raises."""
    raw = await db.get_setting("homeassistant")
    cfg = HomeAssistantConfig.model_validate_json(raw) if raw else HomeAssistantConfig()
    if not cfg.url or not cfg.token:
        return False
    try:
        await ha._request(cfg, "POST", "/api/services/persistent_notification/create", json={
            "title": title, "message": message, "notification_id": notification_id,
        })
        return True
    except ha.HomeAssistantError as exc:
        logger.warning("Home Assistant notification failed: %s", exc.detail)
        return False


# ---------------------------------------------------------------------------
# Background runs
# ---------------------------------------------------------------------------

@dataclass
class ActiveRun:
    run: UpdateRun
    node: Node
    chunks: List[str] = field(default_factory=list)
    done: asyncio.Event = field(default_factory=asyncio.Event)
    stop: threading.Event = field(default_factory=threading.Event)


_active: Dict[str, ActiveRun] = {}      # node id -> run in progress
_runs: Dict[str, ActiveRun] = {}        # run id -> run (in progress or recently finished)
_tasks: Set[asyncio.Task] = set()
_check_locks: Set[str] = set()


def is_busy(node_id: str) -> bool:
    return node_id in _active or node_id in _check_locks


def get_run(run_id: str) -> Optional[ActiveRun]:
    return _runs.get(run_id)


def _new_run(node: Node, kind: str, trigger: str) -> UpdateRun:
    return UpdateRun(id=uuid.uuid4().hex, node_id=node.id, kind=kind, trigger=trigger,  # type: ignore[arg-type]
                     started_at=db.now_iso())


async def _start(node: Node, kind: str, trigger: str,
                 factory: Callable[[threading.Event], Iterator[str]],
                 on_done: Callable[[ActiveRun], "asyncio.Future"]) -> ActiveRun:
    if is_busy(node.id):
        raise UpdateBusyError(f"{node.name} already has an update task running.")
    active = ActiveRun(run=_new_run(node, kind, trigger), node=node)
    _active[node.id] = active
    _runs[active.run.id] = active
    for old in list(_runs)[:-50]:  # keep the last 50 runs tailable
        if old not in {a.run.id for a in _active.values()}:
            _runs.pop(old, None)

    def work() -> None:
        try:
            for chunk in factory(active.stop):
                active.chunks.append(chunk)
        except Exception as exc:  # noqa: BLE001 - surfaced in the log
            active.chunks.append(f"\n[EXCEPTION] {exc}\n")

    async def runner() -> None:
        try:
            await asyncio.to_thread(work)
            active.run.finished_at = db.now_iso()
            active.run.log = "".join(active.chunks)[-200_000:]
            await on_done(active)
            await db.save_update_run(active.run)
        except Exception:  # noqa: BLE001
            logger.exception("Update run %s failed to finish", active.run.id)
        finally:
            _active.pop(node.id, None)
            active.done.set()

    task = asyncio.create_task(runner())
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return active


async def _reboot_blocker(node: Node) -> Optional[str]:
    running = [j for j in await db.list_jobs(node.id) if j.status in ("running", "pending")]
    if running:
        return f"{len(running)} HomeOrch job(s) are running on this node."
    return None


async def start_apply(node: Node, trigger: str = "manual", allow_reboot: bool = False) -> ActiveRun:
    _require_eligible(node)
    state = await db.get_update_state(node.id)
    held = list(state.policy.held_packages)
    blocker = await _reboot_blocker(node) if allow_reboot else None
    outcome = osu.RunOutcome()

    async def on_done(active: ActiveRun) -> None:
        st = await db.get_update_state(node.id)
        _merge_probe(st, outcome.probe)
        now = db.now_iso()
        if outcome.success:
            installed = {p.name for p in outcome.packages}
            remaining = [p for p in st.packages if p.name not in installed]
            _merge_packages(st, remaining, outcome.reboot_required)
            st.last_check = now
            st.last_check_error = None
        st.last_apply = now
        await db.save_update_state(st)
        active.run.status = "success" if outcome.success else "error"
        active.run.summary = outcome.summary or ("Done." if outcome.success else "The update failed.")
        active.run.packages = outcome.packages
        if not outcome.success:
            await notify(f"Update failed on {node.name}", active.run.summary, f"homeorch_update_{node.id}")
        elif outcome.missing_containers:
            await notify(f"Containers stopped on {node.name}", active.run.summary, f"homeorch_update_{node.id}")

    return await _start(node, "apply", trigger,
                        lambda stop: osu.apply_updates(node, held, allow_reboot, outcome, stop, blocker), on_done)


async def start_reboot(node: Node) -> ActiveRun:
    _require_eligible(node)
    blocker = await _reboot_blocker(node)
    if blocker:
        raise UpdateBusyError(f"Not rebooting: {blocker}")
    outcome = osu.RunOutcome()

    async def on_done(active: ActiveRun) -> None:
        st = await db.get_update_state(node.id)
        _merge_probe(st, outcome.probe)
        if outcome.rebooted:
            st.reboot_required = outcome.reboot_required
        await db.save_update_state(st)
        active.run.status = "success" if outcome.success else "error"
        active.run.summary = outcome.summary or ("Rebooted." if outcome.success else "The reboot failed.")
        if not outcome.success:
            await notify(f"Reboot failed on {node.name}", active.run.summary, f"homeorch_update_{node.id}")

    return await _start(node, "reboot", "manual", lambda stop: osu.reboot_node(node, outcome, stop), on_done)


async def run_check(node: Node, trigger: str = "manual") -> NodeUpdateState:
    _require_eligible(node)
    if is_busy(node.id):
        raise UpdateBusyError(f"{node.name} already has an update task running.")
    _check_locks.add(node.id)
    run = _new_run(node, "check", trigger)
    try:
        state = await db.get_update_state(node.id)
        try:
            result = await asyncio.to_thread(osu.check_node, node)
        except (osu.UpdateError, Exception) as exc:  # ExecutorError and friends
            state.last_check = db.now_iso()
            state.last_check_error = str(exc)
            run.summary = str(exc)
        else:
            _merge_probe(state, result.probe)
            _merge_packages(state, result.packages, result.reboot_required)
            state.last_check = db.now_iso()
            state.last_check_error = None
            run.status = "success"
            run.packages = result.packages
            run.summary = (f"{state.updates_pending} update(s) pending, {state.security_pending} security."
                           + (" Reboot needed." if state.reboot_required else ""))
            run.log = "\n".join(result.warnings)
        run.finished_at = db.now_iso()
        await db.save_update_state(state)
        await db.save_update_run(run)
        return state
    finally:
        _check_locks.discard(node.id)


async def prepare(node: Node, sudo_password: Optional[str]) -> NodeUpdateState:
    _require_eligible(node)
    if is_busy(node.id):
        raise UpdateBusyError(f"{node.name} already has an update task running.")
    _check_locks.add(node.id)
    run = _new_run(node, "prepare", "manual")
    try:
        state = await db.get_update_state(node.id)
        try:
            p = await asyncio.to_thread(osu.prepare_node, node, sudo_password)
        except Exception as exc:
            run.summary = str(exc)
            run.finished_at = db.now_iso()
            await db.save_update_run(run)
            raise
        _merge_probe(state, p)
        run.status = "success"
        run.summary = f"Installed {osu.HELPER_PATH} (version {p.helper_version}) and its sudoers rule."
        run.finished_at = db.now_iso()
        await db.save_update_state(state)
        await db.save_update_run(run)
        return state
    finally:
        _check_locks.discard(node.id)


async def shutdown() -> None:
    for active in list(_active.values()):
        active.stop.set()

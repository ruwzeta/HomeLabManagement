"""
Backup orchestration: starts backups, checks and restores in the background, keeps their
history, tracks each job's last result and schedule, and tells Home Assistant when a backup
fails.

As with OS updates, the restic work runs in a worker thread and clients only tail its log,
so closing the browser never interrupts a backup or a restore. One run at a time per node
and per repository, so restic never fights itself over a repository lock.
"""
import asyncio
import json
import logging
import os
import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Callable, Dict, Iterator, List, Optional, Set

from app import database as db
from app.config import settings
from app.models import (
    BackupJob, BackupJobView, BackupOverview, BackupRun, BackupSchedule, BackupSnapshot, BackupTarget,
    BackupTargetPublic, HomeAssistantConfig, Node, RestoreRequest,
)
from app.services import homeassistant as ha
from app.services import restic
from app.services.update_service import notify, parse_time

logger = logging.getLogger(__name__)

WEEKDAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
# A scheduled job is overdue when its last success is older than the longest gap in its
# schedule plus this much slack.
OVERDUE_SLACK = timedelta(hours=6)
SSH_KEY_SETTING = "backup_ssh_key"


class BackupBusyError(Exception):
    pass


# ---------------------------------------------------------------------------
# Schedule
# ---------------------------------------------------------------------------

def _slot(schedule: BackupSchedule, day: datetime) -> datetime:
    hour, minute = (int(x) for x in schedule.time.split(":"))
    return day.replace(hour=hour, minute=minute, second=0, microsecond=0)


def last_slot(schedule: BackupSchedule, now: datetime) -> Optional[datetime]:
    """The most recent scheduled time at or before ``now`` (within a week)."""
    for days_back in range(8):
        day = now - timedelta(days=days_back)
        if WEEKDAYS[day.weekday()] in schedule.days and _slot(schedule, day) <= now:
            return _slot(schedule, day)
    return None


def next_slot(schedule: BackupSchedule, now: datetime) -> Optional[datetime]:
    if not schedule.enabled or not schedule.days:
        return None
    for days_ahead in range(8):
        day = now + timedelta(days=days_ahead)
        if WEEKDAYS[day.weekday()] in schedule.days and _slot(schedule, day) > now:
            return _slot(schedule, day)
    return None


def longest_gap(schedule: BackupSchedule) -> timedelta:
    days = sorted(WEEKDAYS.index(d) for d in set(schedule.days))
    if not days:
        return timedelta(days=7)
    gaps = [(days[(i + 1) % len(days)] - d) % 7 or 7 for i, d in enumerate(days)]
    return timedelta(days=max(gaps))


def is_overdue(job: BackupJob, now: datetime) -> bool:
    if not job.schedule.enabled or not job.schedule.days:
        return False
    since = parse_time(job.last_success_at) or parse_time(job.created_at)
    return bool(since and now - since > longest_gap(job.schedule) + OVERDUE_SLACK)


# ---------------------------------------------------------------------------
# Background runs
# ---------------------------------------------------------------------------

@dataclass
class ActiveRun:
    run: BackupRun
    node: Node
    chunks: List[str] = field(default_factory=list)
    done: asyncio.Event = field(default_factory=asyncio.Event)
    stop: threading.Event = field(default_factory=threading.Event)


_by_node: Dict[str, ActiveRun] = {}
_by_target: Dict[str, ActiveRun] = {}
_runs: Dict[str, ActiveRun] = {}  # run id -> in progress or recently finished
_tasks: Set[asyncio.Task] = set()


def get_run(run_id: str) -> Optional[ActiveRun]:
    return _runs.get(run_id)


def running_runs() -> List[BackupRun]:
    return [a.run for a in _by_node.values()]


def _busy_reason(node: Node, target: BackupTarget) -> Optional[str]:
    if node.id in _by_node:
        return f"{node.name} is already running a backup task."
    if target.id in _by_target:
        return f"Another task is using {target.name}; try again when it finishes."
    return None


async def ssh_key() -> Dict[str, str]:
    raw = await db.get_setting(SSH_KEY_SETTING)
    if raw:
        return json.loads(raw)
    key = restic.generate_ssh_key()
    await db.save_setting(SSH_KEY_SETTING, json.dumps(key))
    return key


async def _target_node(target: BackupTarget) -> Optional[Node]:
    return await db.get_node_by_id(target.node_id)


async def _start(kind: str, trigger: str, node: Node, target: BackupTarget, job_id: Optional[str],
                 work: Callable[[str, restic.Outcome, threading.Event], Iterator[str]],
                 on_done: Optional[Callable[[ActiveRun, restic.Outcome], "asyncio.Future"]] = None) -> ActiveRun:
    busy = _busy_reason(node, target)
    if busy:
        raise BackupBusyError(busy)
    run = BackupRun(id=uuid.uuid4().hex, kind=kind, trigger=trigger, job_id=job_id,  # type: ignore[arg-type]
                    target_id=target.id, node_id=node.id, started_at=db.now_iso())
    active = ActiveRun(run=run, node=node)
    _by_node[node.id] = active
    _by_target[target.id] = active
    _runs[run.id] = active
    for old in list(_runs)[:-50]:  # keep the last 50 runs tailable
        if old not in {a.run.id for a in _by_node.values()}:
            _runs.pop(old, None)
    await db.save_backup_run(run)
    outcome = restic.Outcome()

    def thread() -> None:
        try:
            for chunk in work(run.id, outcome, active.stop):
                active.chunks.append(chunk)
        except restic.Cancelled:
            outcome.status, outcome.summary = "cancelled", "Cancelled."
            active.chunks.append("\nCancelled.\n")
        except Exception as exc:  # noqa: BLE001 - surfaced in the log and the summary
            outcome.status = "error"
            outcome.summary = str(exc) or exc.__class__.__name__
            active.chunks.append(f"\nERROR: {outcome.summary}\n")

    async def runner() -> None:
        try:
            await asyncio.to_thread(thread)
            if active.stop.is_set() and outcome.status not in ("success", "warning"):
                outcome.status, outcome.summary = "cancelled", "Cancelled."
            if outcome.restart_failed:
                outcome.status = "error"
                outcome.summary = (f"{outcome.summary} Couldn't start {', '.join(outcome.restart_failed)} "
                                   "again: start them by hand.").strip()
            run.status = outcome.status  # type: ignore[assignment]
            run.summary = outcome.summary or ("Done." if outcome.status == "success" else "Failed.")
            run.snapshot_id = outcome.snapshot_id
            run.stats = outcome.stats
            run.finished_at = db.now_iso()
            run.log = "".join(active.chunks)[-200_000:]
            await db.save_backup_run(run)
            fresh = await db.get_backup("backup_targets", target.id)
            if fresh and outcome.initialized and not fresh.initialized:
                fresh.initialized = True
                await db.save_backup("backup_targets", fresh)
            if on_done:
                await on_done(active, outcome)
        except Exception:  # noqa: BLE001
            logger.exception("Backup run %s failed to finish", run.id)
        finally:
            _by_node.pop(node.id, None)
            _by_target.pop(target.id, None)
            active.done.set()

    task = asyncio.create_task(runner())
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return active


async def _require(job_or_target: str, item_id: str):
    table = "backup_jobs" if job_or_target == "job" else "backup_targets"
    item = await db.get_backup(table, item_id)
    if not item:
        raise restic.BackupError(f"That backup {job_or_target} no longer exists.")
    return item


async def _require_node(node_id: str) -> Node:
    node = await db.get_node_by_id(node_id)
    if not node:
        raise restic.BackupError("That node no longer exists.")
    return node


async def start_backup(job: BackupJob, trigger: str = "manual") -> ActiveRun:
    node = await _require_node(job.node_id)
    target: BackupTarget = await _require("target", job.target_id)
    target_node = await _target_node(target)
    error = restic.reachability_error(target, node, target_node)
    if error:
        raise restic.BackupError(error)
    busy = _busy_reason(node, target)
    if busy:
        raise BackupBusyError(busy)
    key = await ssh_key() if restic.needs_ssh_key(target, target_node) else None
    staged = None
    if any(s.kind == "homeorch" for s in job.sources):
        staged = str(settings.data_dir / f"backup-staging-{uuid.uuid4().hex}.db")
        await db.snapshot_database(staged)

    async def on_done(active: ActiveRun, outcome: restic.Outcome) -> None:
        if staged:
            try:
                os.remove(staged)
            except OSError:
                pass
        fresh = await db.get_backup("backup_jobs", job.id)
        if not fresh:
            return
        failed_before = fresh.last_status == "error"
        fresh.last_run_id = active.run.id
        fresh.last_run_at = active.run.started_at
        fresh.last_status = active.run.status
        fresh.last_summary = active.run.summary
        if active.run.status in ("success", "warning"):
            fresh.last_success_at = active.run.finished_at
            fresh.last_snapshot_id = active.run.snapshot_id
        await db.save_backup("backup_jobs", fresh)
        notification_id = f"homeorch_backup_{job.id}"
        if active.run.status == "error":
            await notify(f"Backup failed: {job.name}",
                         f"The backup of {node.name} to {target.name} failed: {active.run.summary}", notification_id)
        elif failed_before and active.run.status in ("success", "warning"):
            await _dismiss(notification_id)

    try:
        return await _start("backup", trigger, node, target, job.id,
                            lambda run_id, outcome, stop: restic.run_backup(
                                node, job, target, target_node, run_id, key, staged, outcome, stop), on_done)
    except Exception:
        if staged and os.path.exists(staged):
            os.remove(staged)
        raise


async def start_check(target: BackupTarget, read_data_percent: int = 0) -> ActiveRun:
    node = await _require_node(target.node_id)
    key = await ssh_key() if restic.needs_ssh_key(target, node) else None
    return await _start("check", "manual", node, target, None,
                        lambda run_id, outcome, stop: restic.run_check(node, target, node, run_id, key, outcome,
                                                                       stop, read_data_percent))


async def snapshots(target: BackupTarget) -> List[BackupSnapshot]:
    """Lists the repository's snapshots from the target's node, and records what was found."""
    node = await _require_node(target.node_id)
    key = await ssh_key() if restic.needs_ssh_key(target, node) else None
    node_ids = {n.id for n in await db.get_all_nodes()}
    fresh = await db.get_backup("backup_targets", target.id) or target
    fresh.last_checked = db.now_iso()
    try:
        raw = await asyncio.to_thread(restic.list_snapshots, node, target, node, uuid.uuid4().hex, key)
    except restic.NoRepository:
        fresh.initialized, fresh.snapshot_count, fresh.last_error = False, 0, None
        await db.save_backup("backup_targets", fresh)
        return []
    except Exception as exc:
        fresh.last_error = str(exc)
        await db.save_backup("backup_targets", fresh)
        raise
    found = sorted((restic.to_snapshot(r, node_ids) for r in raw), key=lambda s: s.time, reverse=True)
    fresh.initialized, fresh.snapshot_count, fresh.last_error = True, len(found), None
    await db.save_backup("backup_targets", fresh)
    return found


async def start_restore(target: BackupTarget, req: RestoreRequest) -> ActiveRun:
    snapshot = next((s for s in await snapshots(target) if s.id == req.snapshot_id or s.short_id == req.snapshot_id),
                    None)
    if not snapshot:
        raise restic.BackupError("That snapshot isn't in the repository.")
    node_id = req.node_id or snapshot.node_id
    if not node_id:
        raise restic.BackupError("The node this snapshot came from is gone; choose where to restore it.")
    node = await _require_node(node_id)
    if req.mode == "in_place" and node.id != snapshot.node_id:
        raise restic.BackupError("An in-place restore has to run on the node the snapshot came from. "
                                 "Restore into a folder to put the files on another node.")
    target_node = await _target_node(target)
    error = restic.reachability_error(target, node, target_node)
    if error:
        raise restic.BackupError(error)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    dest = (restic.host_path(node, req.target_path) if req.target_path
            else restic.default_restore_dir(node, snapshot.short_id, stamp))
    job = await db.get_backup("backup_jobs", snapshot.job_id) if snapshot.job_id else None
    stop_containers = job.stop_containers if job and job.node_id == node.id else []
    key = await ssh_key() if restic.needs_ssh_key(target, target_node) else None
    return await _start("restore", "manual", node, target, snapshot.job_id,
                        lambda run_id, outcome, stop: restic.run_restore(
                            node, target, target_node, run_id, key, snapshot, req.mode, dest, req.include,
                            stop_containers, outcome, stop))


async def cancel(run_id: str) -> bool:
    active = _runs.get(run_id)
    if not active or active.done.is_set():
        return False
    active.stop.set()
    try:
        await asyncio.to_thread(restic.cancel, active.node, run_id)
    except Exception as exc:  # noqa: BLE001 - the stop flag still ends the run
        logger.warning("Couldn't remove the restic container of run %s: %s", run_id, exc)
    return True


async def _dismiss(notification_id: str) -> None:
    raw = await db.get_setting("homeassistant")
    cfg = HomeAssistantConfig.model_validate_json(raw) if raw else HomeAssistantConfig()
    if not cfg.url or not cfg.token:
        return
    try:
        await ha._request(cfg, "POST", "/api/services/persistent_notification/dismiss",
                          json={"notification_id": notification_id})
    except ha.HomeAssistantError:
        pass


# ---------------------------------------------------------------------------
# Overview
# ---------------------------------------------------------------------------

async def mark_interrupted() -> None:
    """Runs left 'running' by a HomeOrch restart can't finish any more."""
    for run in await db.list_backup_runs(status="running", limit=200):
        if run.id not in _runs:
            run.status = "error"
            run.summary = "HomeOrch stopped while this was running."
            run.finished_at = run.finished_at or db.now_iso()
            await db.save_backup_run(run)


async def overview(now: Optional[datetime] = None) -> BackupOverview:
    now = now or datetime.now().astimezone()
    await mark_interrupted()
    nodes = {n.id: n for n in await db.get_all_nodes()}
    targets = await db.list_backups("backup_targets")
    target_names = {t.id: t.name for t in targets}
    jobs = []
    for job in await db.list_backups("backup_jobs"):
        nxt = next_slot(job.schedule, now)
        running = next((a.run.id for a in _by_node.values() if a.run.job_id == job.id), None)
        jobs.append(BackupJobView(
            **job.model_dump(), node_name=nodes[job.node_id].name if job.node_id in nodes else "(removed node)",
            target_name=target_names.get(job.target_id, "(removed target)"),
            next_run=nxt.isoformat(timespec="seconds") if nxt else None,
            overdue=is_overdue(job, now), running_run_id=running,
        ))
    return BackupOverview(jobs=jobs, targets=[BackupTargetPublic.from_target(t) for t in targets],
                          running=running_runs())


async def shutdown() -> None:
    for active in list(_by_node.values()):
        active.stop.set()

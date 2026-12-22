"""
The GPU queue: decides which waiting job gets an NVIDIA card, and when.

- One job at a time per machine. Training goes before other jobs, then first come, first served.
- "overnight" jobs start during the overnight hours only. When those end, training is paused
  and continues the next night; other jobs can't continue later, so they are left to finish.
- A job that needs more memory than is free makes room: models are unloaded, then the services
  marked as low priority are stopped until no job needs the card.
- Nothing starts while Gaming mode is on.

Runs inside HomeOrch and uses its local time (set ``TZ``).
"""
import asyncio
import logging
import time
from datetime import datetime
from typing import Awaitable, Callable, Dict, List, Optional, Tuple

from app import database as db
from app.models import Job, LLMEndpoint, Node, QueueItem, QueueSettings, QueueView, QueueWhen
from app.services import docker_ops, executor as ex, gaming, gpu_jobs, host_agent
from app.services.docker_ops import DockerError

logger = logging.getLogger(__name__)

SETTINGS_KEY = "gpu_queue"
TICK_SECONDS = 30
MAKE_ROOM_AGAIN = 600          # seconds before models and services are stopped again for a job that didn't fit
USABLE_SHARE = 0.85            # of the card: the desktop always keeps some, and estimates can exceed the card
PAUSE_GRACE = 30

_locks: Dict[str, asyncio.Lock] = {}
_no_room: Dict[str, float] = {}  # job id -> monotonic time room was last made in vain


# ---------------------------------------------------------------------------
# Settings and time
# ---------------------------------------------------------------------------

async def get_settings() -> QueueSettings:
    raw = await db.get_setting(SETTINGS_KEY)
    return QueueSettings.model_validate_json(raw) if raw else QueueSettings()


async def save_settings(value: QueueSettings) -> QueueSettings:
    await db.save_setting(SETTINGS_KEY, value.model_dump_json())
    gpu_jobs.wake.set()
    return value


def is_overnight(cfg: QueueSettings, now: datetime) -> bool:
    at = now.strftime("%H:%M")
    if cfg.start < cfg.end:
        return cfg.start <= at < cfg.end
    return at >= cfg.start or at < cfg.end


def spoken(value: str) -> str:
    """23:00 -> 11 PM"""
    hour, minute = (int(x) for x in value.split(":"))
    return f"{hour % 12 or 12}{f':{minute:02}' if minute else ''} {'AM' if hour < 12 else 'PM'}"


async def _held(node: Node) -> bool:
    return (await gaming.get_state(node.id)).active


def _stopped_key(node_id: str) -> str:
    return f"gpu_queue_stopped:{node_id}"


async def _stopped_services(node_id: str) -> List[str]:
    raw = await db.get_setting(_stopped_key(node_id))
    return raw.split() if raw else []  # container names have no spaces


async def _save_stopped(node_id: str, names: List[str]) -> None:
    await db.save_setting(_stopped_key(node_id), " ".join(names))


# ---------------------------------------------------------------------------
# Making room
# ---------------------------------------------------------------------------

async def _memory(node: Node, job: Job) -> Tuple[Optional[float], Optional[float]]:
    """(free, total) MB of the fullest card the job would use; None when it can't be read."""
    cards = (await asyncio.to_thread(docker_ops.host_metrics, node)).gpus
    if job.gpus and job.gpus.startswith("device="):
        wanted = {int(i) for i in job.gpus[len("device="):].split(",")}
        cards = [c for c in cards if c.index in wanted]
    elif job.queue and job.queue.training:
        cards = cards[:1]  # "all" makes every card visible, but training uses the first
    known = [(c.memory_total_mb - c.memory_used_mb, c.memory_total_mb) for c in cards
             if c.memory_total_mb is not None and c.memory_used_mb is not None]
    return min(known) if known else (None, None)


async def _set_problem(job_id: str, problem: Optional[str]) -> None:
    job = await db.get_job(job_id)
    if job and job.status == "queued" and job.queue and job.queue.problem != problem:
        job.queue.problem = problem
        await db.save_job(job)


async def _make_room(node: Node, job: Job, running: List[str], cfg: QueueSettings, endpoints: List[LLMEndpoint]) -> bool:
    need = job.queue.vram_gb
    free, total = await _memory(node, job)

    def fits() -> bool:
        return need is not None and free is not None and free >= min(need * 1024, total * USABLE_SHARE)

    if fits():
        return True
    if time.monotonic() - _no_room.get(job.id, -MAKE_ROOM_AGAIN) >= MAKE_ROOM_AGAIN:
        problems: List[str] = []
        if await gaming.unload_models(node, endpoints, problems):
            await asyncio.sleep(gaming.SETTLE_SECONDS)
            free, total = await _memory(node, job)
        low = [n for n in cfg.low_priority.get(node.id, []) if n in running]
        if low and not fits():
            # Saved first, so they come back even if HomeOrch restarts midway.
            await _save_stopped(node.id, sorted({*await _stopped_services(node.id), *low}))
            for name in low:
                try:
                    await asyncio.to_thread(gaming.stop_container, node, name)
                except (DockerError, ex.ExecutorError) as exc:
                    problems.append(f"{name}: {exc}")
            await asyncio.sleep(gaming.SETTLE_SECONDS)
            free, total = await _memory(node, job)
        if problems:
            logger.warning("Making room on %s for %s: %s", node.name, job.name, "; ".join(problems))
    if fits() or need is None or free is None:
        _no_room.pop(job.id, None)
        return True  # when the need or the free memory is unknown, clearing the card is all that can be done
    _no_room.setdefault(job.id, time.monotonic())
    if time.monotonic() - _no_room[job.id] >= MAKE_ROOM_AGAIN:
        _no_room[job.id] = time.monotonic()
    await _set_problem(job.id, f"Needs about {need:.1f} GB of GPU memory, and {free / 1024:.1f} GB is free")
    return False


async def _restart_services(node: Node) -> None:
    left = []
    for name in await _stopped_services(node.id):
        if await _held(node):
            left.append(name)
            continue
        try:
            await asyncio.to_thread(docker_ops.container_action, node, name, "start")
        except (DockerError, ex.ExecutorError) as exc:
            if "No such container" not in str(exc):
                logger.warning("%s didn't start again on %s: %s", name, node.name, exc)
                left.append(name)
    await _save_stopped(node.id, left)


# ---------------------------------------------------------------------------
# The queue
# ---------------------------------------------------------------------------

def _order(job: Job) -> tuple:
    return not job.queue.front, not job.queue.training, job.queue.queued_at


async def _active_jobs(node_id: str) -> List[Job]:
    return [j for j in await db.list_jobs(node_id) if j.queue and j.status in gpu_jobs.ACTIVE]


async def run_node(node: Node, endpoints: List[LLMEndpoint], now: datetime) -> None:
    async with _locks.setdefault(node.id, asyncio.Lock()):
        jobs = await _active_jobs(node.id)
        if not (jobs or await _stopped_services(node.id)) or await _held(node):
            return
        try:
            containers = await asyncio.to_thread(docker_ops.list_gpu_containers, node)
        except (DockerError, ex.ExecutorError) as exc:
            for job in jobs:
                await _set_problem(job.id, f"Can't reach {node.name}: {exc}")
            return
        running = {c.job_id for c in containers if c.job_id}
        if node.connection_type == "local" and (running or any(j.status == "queued" for j in jobs)):
            await asyncio.to_thread(host_agent.keep_awake)

        cfg = await get_settings()
        overnight = is_overnight(cfg, now)
        for job in await _active_jobs(node.id):  # read again: one may have been cancelled while the node answered
            run = await db.get_ml("ml_runs", job.id)
            if job.id in running and job.status == "queued":
                await gpu_jobs.mark_running(job, run)  # HomeOrch restarted just as it was starting
            elif job.id not in running:
                await (gpu_jobs.refresh_run(node, run, job) if run else gpu_jobs.refresh_job(node, job))
            elif job.when == "overnight" and job.queue.training and not overnight:
                try:
                    await gpu_jobs.stop_and_requeue(node, job, PAUSE_GRACE)
                    running.discard(job.id)
                except (DockerError, ex.ExecutorError) as exc:
                    logger.warning("Couldn't pause %s: %s", job.name, exc)
        if running:
            return

        waiting = [j for j in await db.list_jobs(node.id) if j.status == "queued" and j.queue]
        for job in sorted((j for j in waiting if j.when == "now" or overnight), key=_order):
            if await _make_room(node, job, [c.name for c in containers], cfg, endpoints):
                await gpu_jobs.launch(node, job.id, lambda: _held(node))
                return
        await _restart_services(node)


async def recover() -> None:
    """At startup: a job that was being launched when HomeOrch stopped goes back to waiting."""
    for job in await db.list_jobs():
        if job.queue and job.status == "pending":
            run = await db.get_ml("ml_runs", job.id)
            await gpu_jobs.enqueue(job, run, vram_gb=job.queue.vram_gb, front=True)


async def tick(endpoints: List[LLMEndpoint], now: Optional[datetime] = None) -> None:
    now = now or datetime.now().astimezone()

    async def one(node: Node) -> None:
        if _locks.setdefault(node.id, asyncio.Lock()).locked():
            if node.connection_type == "local":
                await asyncio.to_thread(host_agent.keep_awake)
            return  # still pulling an image; the next tick looks again
        try:
            await run_node(node, endpoints, now)
        except Exception:  # noqa: BLE001 - one bad node must not stop the others
            logger.exception("GPU queue failed on %s", node.name)

    await asyncio.gather(*(one(n) for n in await gaming.nvidia_nodes()))


async def run_forever(all_endpoints: Callable[[], Awaitable[List[LLMEndpoint]]]) -> None:
    ticks: set = set()

    async def guarded() -> None:
        try:
            await tick(await all_endpoints())
        except Exception:  # noqa: BLE001
            logger.exception("GPU queue tick failed")

    while True:
        try:
            await asyncio.wait_for(gpu_jobs.wake.wait(), TICK_SECONDS)
        except asyncio.TimeoutError:
            pass
        gpu_jobs.wake.clear()
        task = asyncio.create_task(guarded())  # not awaited: one node's long image pull must not hold up the others
        ticks.add(task)
        task.add_done_callback(ticks.discard)


# ---------------------------------------------------------------------------
# What the dashboard shows and changes
# ---------------------------------------------------------------------------

async def view(now: Optional[datetime] = None) -> QueueView:
    now = now or datetime.now().astimezone()
    cfg = await get_settings()
    overnight = is_overnight(cfg, now)
    items: List[QueueItem] = []
    stopped: Dict[str, List[str]] = {}
    for node in await gaming.nvidia_nodes():
        if names := await _stopped_services(node.id):
            stopped[node.id] = names
        held = await _held(node)
        jobs = await _active_jobs(node.id)
        ahead = next((j.name for j in jobs if j.status in ("running", "pending")), None)
        for job in sorted(jobs, key=lambda j: (j.status == "queued", *_order(j))):
            run = await db.get_ml("ml_runs", job.id)
            if job.status == "pending":
                note = "Starting. The first run pulls the image, which can take several minutes"
            elif job.status != "queued":
                pauses = job.queue.training and job.when == "overnight"
                note = f"Pauses at {spoken(cfg.end)} and continues the next night" if pauses else ""
            elif held:
                note = "Waits until Gaming mode ends"
            elif job.when == "overnight" and not overnight:
                note = f"{'Continues' if job.queue.front else 'Starts'} at {spoken(cfg.start)}"
            elif ahead:
                note = f"Next, after {ahead}"
            else:
                note = job.queue.problem or "Starting soon"
                ahead = job.name
            items.append(QueueItem(
                id=job.id, name=job.name, node_id=node.id, node_name=node.name, training=job.queue.training, ml=run is not None, when=job.when,
                status=job.status, epoch=run.epoch if run else None, epochs=run.epochs if run else None,
                vram_gb=job.queue.vram_gb, note=note))
    return QueueView(settings=cfg, overnight=overnight, clock=spoken(now.strftime("%H:%M")), jobs=items, stopped_services=stopped)


async def set_when(job_id: str, when: QueueWhen) -> bool:
    job = await db.get_job(job_id)
    if not job or not job.queue or job.status not in gpu_jobs.ACTIVE:
        return False
    job.when = when
    _no_room.pop(job_id, None)
    await db.save_job(job)
    run = await db.get_ml("ml_runs", job_id)
    if run:
        run.when = when
        await db.save_ml("ml_runs", run)
    gpu_jobs.wake.set()
    return True

"""
Gaming mode: frees a node's NVIDIA GPU before playing, and gives it back afterwards.

Starting it stops the node's GPU jobs and GPU containers and unloads models from LLM
servers HomeOrch doesn't run itself. While it is on, new GPU jobs on the node are refused.
Ending it starts the containers it stopped. Stopped jobs are not restarted; ML Studio training
can be resumed.
"""
import asyncio
import logging
from typing import Dict, List, Optional
from urllib.parse import urlparse

from app import database as db
from app.models import GamingJob, GamingNode, GamingState, GpuContainer, GpuNode, Job, LLMEndpoint, LoadedModel, Node
from app.services import docker_ops, executor as ex, host_agent, jobs as job_service, llm, ml as ml_service
from app.services.docker_ops import DockerError
from app.services.llm import LLMError

logger = logging.getLogger(__name__)

STOP_GRACE = 10          # seconds a job or service gets to exit before it is killed
MODEL_TIMEOUT = 5.0      # an LLM server that doesn't answer by then is treated as not running
SETTLE_SECONDS = 1.0     # the driver releases memory shortly after a process ends
STOPPED_BY = "Stopped by Gaming mode"
INTERRUPTED = "HomeOrch restarted before the GPU was free. Try again, or end Gaming mode."
HOST_ALIASES = {"localhost", "127.0.0.1", "::1", "host.docker.internal"}

_locks: Dict[str, asyncio.Lock] = {}
_tasks: set[asyncio.Task] = set()


class GamingError(Exception):
    pass


def _key(node_id: str) -> str:
    return f"gaming:{node_id}"


async def get_state(node_id: str) -> GamingState:
    raw = await db.get_setting(_key(node_id))
    return GamingState.model_validate_json(raw) if raw else GamingState(node_id=node_id)


async def _save(state: GamingState) -> GamingState:
    await db.save_setting(_key(state.node_id), state.model_dump_json())
    return state


async def recover_interrupted() -> None:
    """At startup, nothing is freeing a GPU any more: offers a retry for what a restart cut short."""
    for node in await db.get_all_nodes():
        state = await get_state(node.id)
        if state.phase == "freeing":
            state.phase, state.problems = "attention", [INTERRUPTED]
            await _save(state)


async def require_gpu_free_for_jobs(node: Node) -> None:
    """Refuses a new GPU job while the node is in Gaming mode."""
    if (await get_state(node.id)).active:
        raise GamingError(f"Gaming mode is on for {node.name}, so GPU jobs are held. End Gaming mode, then start it again.")


async def nvidia_nodes() -> List[Node]:
    """Nodes with an NVIDIA GPU. The machine HomeOrch runs on is checked through the host agent,
    because its GPU is invisible from HomeOrch's container until then."""
    nodes = await db.get_all_nodes()
    for node in nodes:
        known = node.gpu_vendor == "nvidia" and node.gpu_vram_gb
        if node.connection_type == "local" and not known:
            gpus, _ = await asyncio.to_thread(host_agent.read_gpus)
            if gpus:
                docker_ops.apply_host_gpus(node, gpus)
                await db.save_node(node)
    return [n for n in nodes if n.gpu_vendor == "nvidia"]


# ---------------------------------------------------------------------------
# What is using the GPU
# ---------------------------------------------------------------------------

async def _describe_job(node: Node, job_id: str) -> GamingJob:
    run = await db.get_ml("ml_runs", job_id)
    if run:
        if run.kind == "train":
            # The saved run is only as recent as the last look at ML Studio. This one is not saved:
            # it could overwrite a run that is being stopped meanwhile.
            await asyncio.to_thread(ml_service.update_progress, node, run)
        return GamingJob(id=job_id, name=run.name, training=run.kind == "train", epoch=run.epoch, epochs=run.epochs)
    job = await db.get_job(job_id)
    return GamingJob(id=job_id, name=job.name if job else f"job {job_id}")


def _on_node(endpoint: LLMEndpoint, node: Node) -> bool:
    if endpoint.node_id:
        return endpoint.node_id == node.id
    host = (urlparse(endpoint.base_url).hostname or "").lower()
    return host == node.hostname.lower() or (node.connection_type == "local" and host in HOST_ALIASES)


async def _loaded_models(endpoint: LLMEndpoint) -> List[LoadedModel]:
    base = {"service_id": endpoint.service_id, "service_name": endpoint.service_name}
    if endpoint.api_kind == "ollama":
        return [LoadedModel(**base, name=m.get("name") or m.get("model", ""),
                            vram_mb=round(m["size_vram"] / 1024 ** 2, 1) if m.get("size_vram") else 0)
                for m in await llm.running_models(endpoint)]
    models = await llm.list_models(endpoint)
    # Servers that don't report a status keep the model they serve loaded for as long as they run.
    return [LoadedModel(**base, name=m.name, can_unload=m.status is not None)
            for m in models if m.status in (None, "loaded", "loading")]


async def _models_on(node: Node, endpoints: List[LLMEndpoint]) -> List[LoadedModel]:
    async def one(endpoint: LLMEndpoint) -> List[LoadedModel]:
        try:
            return await asyncio.wait_for(_loaded_models(endpoint), MODEL_TIMEOUT)
        except (LLMError, asyncio.TimeoutError, ValueError, KeyError):
            return []  # not running, or not answering
    found = await asyncio.gather(*(one(e) for e in endpoints if _on_node(e, node)))
    # Ollama can keep a model in RAM only; it doesn't hold the GPU then.
    return [m for models in found for m in models if m.vram_mb is None or m.vram_mb > 0]


async def overview(endpoints: List[LLMEndpoint]) -> List[GpuNode]:
    async def one(node: Node) -> GpuNode:
        metrics, state, models = await asyncio.gather(
            asyncio.to_thread(docker_ops.host_metrics, node), get_state(node.id), _models_on(node, endpoints))
        view = GpuNode(node_id=node.id, node_name=node.name, reachable=metrics.reachable, error=metrics.error,
                       gpus=metrics.gpus, gpu_error=metrics.gpu_error, models=models, gaming=state)
        if metrics.reachable:
            try:
                containers = await asyncio.to_thread(docker_ops.list_gpu_containers, node)
            except (DockerError, ex.ExecutorError) as exc:
                view.error = str(exc)
            else:
                view.jobs = [await _describe_job(node, c.job_id) for c in containers if c.job_id]
                view.containers = [c for c in containers if not c.job_id]
        return view
    return list(await asyncio.gather(*(one(n) for n in await nvidia_nodes())))


async def gaming_nodes() -> List[GamingNode]:
    return [GamingNode(node_id=n.id, node_name=n.name, gaming=await get_state(n.id)) for n in await nvidia_nodes()]


# ---------------------------------------------------------------------------
# Start and end
# ---------------------------------------------------------------------------

async def _mark_stopped(node: Node, job_id: str) -> None:
    now = db.now_iso()
    job = await db.get_job(job_id)
    if job:
        job.status, job.finished_at, job.error = "cancelled", now, STOPPED_BY
        await db.save_job(job)
    run = await db.get_ml("ml_runs", job_id)
    if run:
        await asyncio.to_thread(ml_service.update_progress, node, run)
        run.status, run.finished_at, run.summary, run.result_loaded = "cancelled", now, STOPPED_BY, True
        await db.save_ml("ml_runs", run)


async def stop_if_gaming(node: Node, job: Job) -> bool:
    """For a job that was still being launched (pulling its image, say) when Gaming mode started."""
    if not job.gpus or not (await get_state(node.id)).active:
        return False
    await asyncio.to_thread(job_service.cancel_job, node, job, STOP_GRACE)
    await _mark_stopped(node, job.id)
    return True


async def _guarded(what: str, action, problems: List[str]) -> bool:
    try:
        await action
        return True
    except (DockerError, ex.ExecutorError, LLMError, asyncio.TimeoutError) as exc:
        problems.append(f"{what}: {str(exc) or 'timed out'}")
        return False


def _stop_container(node: Node, name: str) -> None:
    docker_ops.validate_container_ref(name)
    with ex.get_executor(node) as executor:
        result = executor.run(f"docker stop -t {STOP_GRACE} {name}", timeout=STOP_GRACE + 30)
    if not result.ok and "No such container" not in result.stderr:
        raise DockerError((result.stderr or result.stdout).strip()[:300] or "docker stop failed")


async def _free(node: Node, state: GamingState, endpoints: List[LLMEndpoint]) -> None:
    problems: List[str] = []
    containers: List[GpuContainer] = []
    try:
        containers = await asyncio.to_thread(docker_ops.list_gpu_containers, node)
    except (DockerError, ex.ExecutorError) as exc:
        problems.append(f"Can't list the GPU containers on {node.name}: {exc}")
    jobs = [await _describe_job(node, c.job_id) for c in containers if c.job_id]
    services = [c.name for c in containers if not c.job_id]
    # Saved before anything is stopped, so ending Gaming mode works even if HomeOrch restarts midway.
    # A repeated start adds to what the first one already stopped.
    state.stopped_jobs += [j for j in jobs if j.id not in {s.id for s in state.stopped_jobs}]
    state.stopped_containers += [s for s in services if s not in state.stopped_containers]
    await _save(state)

    async def stop(container: GpuContainer) -> None:
        await asyncio.to_thread(_stop_container, node, container.name)
        if container.job_id:
            await _mark_stopped(node, container.job_id)

    await asyncio.gather(*(_guarded(f"{c.name} is still running", stop(c), problems) for c in containers))

    # Servers HomeOrch runs were just stopped, so what still answers runs outside it.
    by_id = {e.service_id: e for e in endpoints}

    async def unload(model: LoadedModel) -> None:
        if not model.can_unload:
            raise LLMError("this server can't unload it. Close the server to free its memory.")
        await llm.set_model_loaded(by_id[model.service_id], model.name, False)

    for model in await _models_on(node, endpoints):
        if await _guarded(f"{model.name} is still loaded in {model.service_name}",
                          asyncio.wait_for(unload(model), 15), problems):
            state.unloaded_models.append(model.name)

    await asyncio.sleep(SETTLE_SECONDS)
    cards = [g for g in (await asyncio.to_thread(docker_ops.host_metrics, node)).gpus
             if g.memory_total_mb is not None and g.memory_used_mb is not None]
    if cards:
        state.total_mb = sum(g.memory_total_mb for g in cards)
        state.free_mb = state.total_mb - sum(g.memory_used_mb for g in cards)
    state.problems = problems
    state.phase = "attention" if problems else "ready"
    await _save(state)


async def _run_shielded(work) -> None:
    """Runs to completion even if the browser that asked goes away."""
    task = asyncio.create_task(work)
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    await asyncio.shield(task)


async def start(node: Node, endpoints: List[LLMEndpoint]) -> GamingState:
    if node.gpu_vendor != "nvidia":
        raise GamingError(f"{node.name} has no NVIDIA GPU.")

    async def work() -> None:
        async with _locks.setdefault(node.id, asyncio.Lock()):
            state = await get_state(node.id)
            if not state.active:
                state = GamingState(node_id=node.id, started_at=db.now_iso())
            state.phase, state.problems = "freeing", []
            await _save(state)  # from here on new GPU jobs are refused
            try:
                await _free(node, state, endpoints)
            except Exception as exc:
                logger.exception("Gaming mode could not free the GPU on %s", node.name)
                state.phase, state.problems = "attention", [f"Freeing the GPU failed: {type(exc).__name__}: {exc}"]
                await _save(state)

    await _run_shielded(work())
    return await get_state(node.id)


async def end(node: Node) -> GamingState:
    async def work() -> None:
        async with _locks.setdefault(node.id, asyncio.Lock()):
            state = await get_state(node.id)
            if not state.active:
                return
            problems: List[str] = []
            results = await asyncio.gather(*(
                _guarded(f"{name} didn't start again", asyncio.to_thread(docker_ops.container_action, node, name, "start"),
                         problems)
                for name in state.stopped_containers))
            failed = [n for n, ok in zip(state.stopped_containers, results) if not ok]
            await _save(GamingState(node_id=node.id, problems=problems, stopped_containers=failed,
                                    stopped_jobs=state.stopped_jobs))

    await _run_shielded(work())
    return await get_state(node.id)


async def job_resumed(node_id: str, job_id: str) -> None:
    """Drops a job from the list of stopped jobs once it runs again."""
    async with _locks.setdefault(node_id, asyncio.Lock()):
        state = await get_state(node_id)
        if state.active:
            return  # started meanwhile, so the job was stopped again
        left = [j for j in state.stopped_jobs if j.id != job_id]
        if len(left) != len(state.stopped_jobs):
            state.stopped_jobs = left
            await _save(state)


async def dismiss(node_id: str) -> Optional[GamingState]:
    """Clears what is left to read from the last session."""
    state = await get_state(node_id)
    return state if state.active else await _save(GamingState(node_id=node_id))

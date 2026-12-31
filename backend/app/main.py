import asyncio
import logging
import os
import secrets
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.config import API_TOKEN_GENERATED, settings
from app.database import init_db
from app.security import browser_request_error
from app.routers import (
    access, agents, backups, connectors, datahealth, deploy, devservers, docs, files, fleet, gpu, homeassistant, insights, jobs, llm, media, ml, nodes, packs, planner, services, updates,
)
from app.services.agents import AgentError
from app.services.compose_import import ComposeImportError
from app.services.connectors import ConnectorError
from app.services.docker_ops import DockerError
from app.services.executor import ExecutorError
from app.services.gaming import GamingError
from app.services.homeassistant import HomeAssistantError
from app.services.host_agent import HostAgentError
from app.services.llm import LLMError
from app.services.media import MediaError
from app.services.ml import MLError
from app.services import (
    backup_scheduler, backup_service, connectors as connectors_service, gaming, gpu_queue, insights as insights_service, update_scheduler, update_service,
)
from app.services.restic import BackupError
from app.services.os_updates import UpdateError
from app.services.packs import PackError

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    await gaming.recover_interrupted()
    if API_TOKEN_GENERATED:
        logging.getLogger("homeorch").warning(
            "No HOMEORCH_API_TOKEN set, so HomeOrch generated one and saved it in %s. "
            "Paste it when the dashboard asks: %s", settings.api_token_file, settings.api_token)
    elif not os.environ.get("HOMEORCH_API_TOKEN"):
        logging.getLogger("homeorch").info("Using the API token saved in %s.", settings.api_token_file)
    scheduler = asyncio.create_task(update_scheduler.run_forever()) if settings.update_scheduler else None
    sampler = asyncio.create_task(insights_service.run_forever()) if settings.metrics_sampler else None
    backups_task = asyncio.create_task(backup_scheduler.run_forever()) if settings.backup_scheduler else None
    queue_task = asyncio.create_task(gpu_queue.run_forever(llm._all_endpoints)) if settings.gpu_queue else None
    checks_task = asyncio.create_task(connectors_service.run_forever()) if settings.connector_checks else None
    yield
    for task in (scheduler, sampler, backups_task, queue_task, checks_task):
        if task:
            task.cancel()
    await update_service.shutdown()
    await backup_service.shutdown()


app = FastAPI(title=settings.app_name, version=settings.version, lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    # Loopback origins (a dev frontend on another port) are always allowed, as in app/security.py.
    allow_origin_regex=r"^https?://(localhost|127\.0\.0\.1|\[::1\])(:\d+)?$",
    allow_credentials="*" not in settings.cors_origins,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def require_api_token(request: Request, call_next):
    path = request.url.path
    if path.startswith("/api/") and request.method != "OPTIONS":
        refused = browser_request_error(request.headers.get("origin"), request.headers.get("host", ""),
                                        settings.cors_origins, settings.allowed_hosts, bool(settings.api_token),
                                        request.headers.get("sec-fetch-site"))
        if refused:
            return JSONResponse(status_code=403, content={"detail": refused})
    if settings.api_token and path.startswith("/api/") and path != "/api/health" and request.method != "OPTIONS":
        auth = request.headers.get("authorization", "")
        token = auth[7:] if auth.lower().startswith("bearer ") else ""
        if not token and request.method == "GET":
            # Downloads opened as plain links can't set a header.
            token = request.query_params.get("token", "")
        if not secrets.compare_digest(token.encode(), settings.api_token.encode()):
            return JSONResponse(status_code=401, content={"detail": "Missing or invalid API token"})
    return await call_next(request)


@app.exception_handler(ExecutorError)
async def executor_error_handler(_: Request, exc: ExecutorError):
    return JSONResponse(status_code=502, content={"detail": str(exc)})


@app.exception_handler(AgentError)
async def agent_error_handler(_: Request, exc: AgentError):
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})


@app.exception_handler(ConnectorError)
async def connector_error_handler(_: Request, exc: ConnectorError):
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})


@app.exception_handler(PackError)
async def pack_error_handler(_: Request, exc: PackError):
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})


@app.exception_handler(ComposeImportError)
async def compose_import_error_handler(_: Request, exc: ComposeImportError):
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})


@app.exception_handler(DockerError)
async def docker_error_handler(_: Request, exc: DockerError):
    return JSONResponse(status_code=400, content={"detail": str(exc)})


@app.exception_handler(HostAgentError)
async def host_agent_error_handler(_: Request, exc: HostAgentError):
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})


@app.exception_handler(HomeAssistantError)
async def home_assistant_error_handler(_: Request, exc: HomeAssistantError):
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})


@app.exception_handler(MediaError)
async def media_error_handler(_: Request, exc: MediaError):
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})


@app.exception_handler(UpdateError)
async def update_error_handler(_: Request, exc: UpdateError):
    return JSONResponse(status_code=400, content={"detail": str(exc)})


@app.exception_handler(update_service.UpdateBusyError)
async def update_busy_handler(_: Request, exc: update_service.UpdateBusyError):
    return JSONResponse(status_code=409, content={"detail": str(exc)})


@app.exception_handler(BackupError)
async def backup_error_handler(_: Request, exc: BackupError):
    return JSONResponse(status_code=400, content={"detail": str(exc)})


@app.exception_handler(backup_service.BackupBusyError)
async def backup_busy_handler(_: Request, exc: backup_service.BackupBusyError):
    return JSONResponse(status_code=409, content={"detail": str(exc)})


@app.exception_handler(MLError)
async def ml_error_handler(_: Request, exc: MLError):
    return JSONResponse(status_code=400, content={"detail": str(exc)})


@app.exception_handler(GamingError)
async def gaming_error_handler(_: Request, exc: GamingError):
    return JSONResponse(status_code=409, content={"detail": str(exc)})


@app.exception_handler(LLMError)
async def llm_error_handler(_: Request, exc: LLMError):
    return JSONResponse(status_code=502, content={"detail": str(exc)})


app.include_router(nodes.router)
app.include_router(fleet.router)
app.include_router(gpu.router)
app.include_router(services.router)
app.include_router(packs.router)
app.include_router(planner.router)
app.include_router(deploy.router)
app.include_router(jobs.router)
app.include_router(llm.router)
app.include_router(devservers.router)
app.include_router(homeassistant.router)
app.include_router(media.router)
app.include_router(updates.router)
app.include_router(ml.router)
app.include_router(insights.router)
app.include_router(datahealth.router)
app.include_router(docs.router)
app.include_router(backups.router)
app.include_router(files.router)
app.include_router(agents.router)
app.include_router(connectors.router)
app.include_router(access.router)


@app.get("/api/health")
async def health_check():
    return {
        "status": "healthy",
        "app": settings.app_name,
        "version": settings.version,
        "auth_required": bool(settings.api_token),
    }


# Serve the built frontend if present.
frontend_dist = Path(__file__).resolve().parent.parent.parent / "frontend" / "dist"
if frontend_dist.exists() and (frontend_dist / "index.html").exists():
    app.mount("/assets", StaticFiles(directory=frontend_dist / "assets"), name="assets")

    @app.get("/{full_path:path}")
    async def serve_frontend(full_path: str):
        if full_path.startswith("api/"):
            return JSONResponse(status_code=404, content={"detail": "Not found"})
        file_path = (frontend_dist / full_path).resolve()
        if file_path.is_file() and frontend_dist.resolve() in file_path.parents:
            return FileResponse(file_path)
        return FileResponse(frontend_dist / "index.html")

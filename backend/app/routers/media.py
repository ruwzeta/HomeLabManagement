import asyncio
from typing import List, Optional

from fastapi import APIRouter, Body

from app.context import build_render_context
from app.database import get_setting, save_setting
from app.models import MediaConfig, MediaConfigPublic, MediaUserCreate, MediaWireRequest
from app.services import media

router = APIRouter(prefix="/api/media", tags=["Media"])

SETTING_KEY = "media"


async def _stored() -> MediaConfig:
    raw = await get_setting(SETTING_KEY)
    return MediaConfig.model_validate_json(raw) if raw else MediaConfig()


async def _config() -> MediaConfig:
    return media.resolve_urls(await _stored(), await build_render_context())


@router.get("/config", response_model=MediaConfigPublic)
async def get_config():
    return MediaConfigPublic.from_config(await _stored())


@router.put("/config", response_model=MediaConfigPublic)
async def update_config(payload: MediaConfig):
    # The API never returns the keys, so an empty value means "unchanged".
    stored = await _stored()
    payload.jellyfin_api_key = payload.jellyfin_api_key or stored.jellyfin_api_key
    payload.jellyseerr_api_key = payload.jellyseerr_api_key or stored.jellyseerr_api_key
    await save_setting(SETTING_KEY, payload.model_dump_json())
    return MediaConfigPublic.from_config(payload)


@router.get("/status")
async def get_status():
    """Jellyfin and Jellyseerr health. Never errors: each part reports its own problem."""
    cfg = await _config()
    jellyfin, jellyseerr = await asyncio.gather(media.jellyfin_status(cfg), media.jellyseerr_status(cfg))
    return {"jellyfin": jellyfin, "jellyseerr": jellyseerr}


@router.post("/jellyfin/scan")
async def scan_library(library_id: Optional[str] = None):
    return {"message": await media.scan_library(await _config(), library_id)}


@router.post("/jellyfin/transcoding")
async def setup_transcoding():
    ctx = await build_render_context()
    alloc = ctx.active_allocations.get("jellyfin")
    if not alloc:
        raise media.MediaError("Place Jellyfin on a node in the planner so HomeOrch knows its GPU.", 400)
    cfg = media.resolve_urls(await _stored(), ctx)
    return {"message": await media.setup_transcoding(cfg, ctx.node_map[alloc.node_id])}


@router.get("/users")
async def list_users():
    return await media.users(await _config())


@router.post("/users")
async def create_user(payload: MediaUserCreate):
    return {"message": await media.create_user(await _config(), payload.name, payload.password)}


@router.post("/users/import")
async def import_users(ids: List[str] = Body(..., embed=True)):
    return {"message": await media.import_users(await _config(), ids)}


@router.post("/users/{user_id}/{action}")
async def user_action(user_id: str, action: str):
    if action not in ("enable", "disable"):
        raise media.MediaError(f"Unsupported user action: {action}", 400)
    return {"message": await media.set_user_disabled(await _config(), user_id, action == "disable")}


@router.get("/requests")
async def list_requests(filter: str = "pending"):
    return {"requests": await media.requests(await _config(), filter)}


@router.post("/requests/{request_id}/{action}")
async def request_action(request_id: int, action: str):
    return {"message": await media.set_request_status(await _config(), request_id, action)}


@router.post("/wire")
async def wire(payload: MediaWireRequest):
    stored, ctx = await _stored(), await build_render_context()
    cfg = media.resolve_urls(stored, ctx)
    if not cfg.jellyseerr_api_key:
        key = await media.first_login(cfg, ctx, payload.username, payload.password)
        # Saved before wiring, so a retry after a later failure doesn't need the login again.
        stored.jellyseerr_api_key = cfg.jellyseerr_api_key = key
        await save_setting(SETTING_KEY, stored.model_dump_json())
    return {"message": await media.wire(cfg, ctx)}

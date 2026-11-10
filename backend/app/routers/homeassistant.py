import asyncio
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Body
from fastapi.responses import StreamingResponse

from app.context import require_node
from app.database import get_node_by_id, get_setting, save_setting
from app.models import (
    HomeAssistantAutomationPreset,
    HomeAssistantBackup,
    HomeAssistantBackupCreate,
    HomeAssistantBackupSchedule,
    HomeAssistantConfig,
    HomeAssistantConfigPublic,
    HomeAssistantPruneRequest,
    Node,
)
from app.services import homeassistant as ha
from app.services.executor import ExecutorError

router = APIRouter(prefix="/api/homeassistant", tags=["Home Assistant"])

SETTING_KEY = "homeassistant"


async def _config() -> HomeAssistantConfig:
    raw = await get_setting(SETTING_KEY)
    return HomeAssistantConfig.model_validate_json(raw) if raw else HomeAssistantConfig()


async def _node(cfg: HomeAssistantConfig) -> Node:
    if not cfg.node_id:
        raise ha.HomeAssistantError("Choose the node that runs the Home Assistant VM first.", 400)
    return await require_node(cfg.node_id)


@router.get("/config", response_model=HomeAssistantConfigPublic)
async def get_config():
    return HomeAssistantConfigPublic.from_config(await _config())


@router.put("/config", response_model=HomeAssistantConfigPublic)
async def update_config(payload: HomeAssistantConfig):
    if payload.node_id:
        await require_node(payload.node_id)
    existing = await _config()
    if not payload.token:
        # The API never returns the token, so an empty value means "unchanged".
        payload.token = existing.token
    if not payload.backup_schedule.last_scheduled_at:
        payload.backup_schedule.last_scheduled_at = existing.backup_schedule.last_scheduled_at
    await save_setting(SETTING_KEY, payload.model_dump_json())
    return HomeAssistantConfigPublic.from_config(payload)


async def _vm_status(cfg: HomeAssistantConfig) -> dict:
    node = await get_node_by_id(cfg.node_id) if cfg.node_id else None
    if not node:
        return {"error": "Choose the node that runs the Home Assistant VM."}
    try:
        return {"error": None, "node_name": node.name, **await asyncio.to_thread(ha.vm_info, node, cfg.vm_name)}
    except (ExecutorError, ha.HomeAssistantError) as exc:
        return {"error": str(exc), "node_name": node.name}


@router.get("/status")
async def get_status():
    """VM state (over SSH) and HA version/updates (REST API). Never errors: each part reports its own problem."""
    cfg = await _config()
    vm, ha_info = await asyncio.gather(_vm_status(cfg), ha.ha_status(cfg))
    return {"vm": vm, "ha": ha_info}


@router.post("/vm/{action}")
async def vm_action(action: str):
    cfg = await _config()
    output = await asyncio.to_thread(ha.vm_action, await _node(cfg), cfg.vm_name, action)
    return {"message": output or f"Sent {action} to {cfg.vm_name}"}


@router.get("/usb")
async def list_usb():
    cfg = await _config()
    return {"devices": await asyncio.to_thread(ha.usb_devices, await _node(cfg), cfg.vm_name)}


@router.post("/usb/{usb_id}/{action}")
async def usb_action(usb_id: str, action: str):
    cfg = await _config()
    return {"message": await asyncio.to_thread(ha.usb_action, await _node(cfg), cfg.vm_name, usb_id, action)}


@router.post("/updates/{entity_id}/install")
async def install_update(entity_id: str):
    return {"message": await ha.install_update(await _config(), entity_id)}


@router.get("/backups")
async def list_backups() -> Dict[str, List[HomeAssistantBackup]]:
    return {"backups": await ha.list_backups(await _config())}


@router.post("/backups")
async def create_backup(payload: Optional[HomeAssistantBackupCreate] = Body(default=None)):
    name = payload.name if payload else ""
    return {"message": await ha.create_backup(await _config(), name=name)}


@router.put("/backups/schedule", response_model=HomeAssistantConfigPublic)
async def update_backup_schedule(schedule: HomeAssistantBackupSchedule):
    cfg = await _config()
    if not schedule.last_scheduled_at:
        schedule.last_scheduled_at = cfg.backup_schedule.last_scheduled_at
    cfg.backup_schedule = schedule
    await save_setting(SETTING_KEY, cfg.model_dump_json())
    return HomeAssistantConfigPublic.from_config(cfg)


@router.post("/backups/prune")
async def prune_backups(payload: HomeAssistantPruneRequest):
    return await ha.prune_backups(await _config(), payload.keep_last)


@router.delete("/backups/{slug}")
async def delete_backup(slug: str):
    return {"message": await ha.delete_backup(await _config(), slug)}


@router.get("/backups/{slug}/download")
async def download_backup(slug: str):
    if not ha.BACKUP_SLUG_RE.match(slug):
        raise ha.HomeAssistantError(f"Invalid backup slug: {slug}", 400)
    cfg = await _config()
    return StreamingResponse(
        ha.download_backup(cfg, slug),
        media_type="application/x-tar",
        headers={"Content-Disposition": f'attachment; filename="ha-backup-{slug}.tar"'},
    )


@router.get("/automations/presets")
async def get_automation_presets() -> Dict[str, List[HomeAssistantAutomationPreset]]:
    return {"presets": await ha.list_automation_presets(await _config())}


@router.post("/automations/presets")
async def install_automation_presets(preset_ids: List[str] = Body(default=[], embed=True)):
    return await ha.install_automation_presets(await _config(), preset_ids or None)


@router.get("/entities")
async def list_entities():
    return {"entities": await ha.entities(await _config())}


@router.post("/services/{domain}/{service}")
async def call_service(domain: str, service: str, data: Dict[str, Any] = Body(...)):
    return {"message": await ha.call_service(await _config(), domain, service, data)}


@router.post("/cast/setup")
async def setup_cast(known_hosts: List[str] = Body(default=[], embed=True)):
    return {"message": await ha.setup_cast(await _config(), known_hosts)}


@router.post("/weather/setup")
async def setup_weather():
    return {"message": await ha.setup_environment_canada(await _config())}

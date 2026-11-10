"""
Runs scheduled backups. Checks every minute and starts each job whose scheduled time has
passed, one at a time.

Like the update scheduler it runs inside HomeOrch, so nothing happens while HomeOrch is
stopped; a time missed that way is caught up within a day. Times use the container's local
time zone (set ``TZ``).
"""
import asyncio
import logging
from datetime import datetime, timedelta
from typing import Optional

from app import database as db
from app.models import BackupSchedule, HomeAssistantConfig
from app.services import backup_service as svc
from app.services import homeassistant as ha
from app.services.update_service import parse_time

logger = logging.getLogger(__name__)

CATCH_UP_FOR = timedelta(hours=24)
TICK_SECONDS = 60


async def _tick_homeassistant(now: datetime) -> None:
    raw = await db.get_setting("homeassistant")
    if not raw:
        return
    cfg = HomeAssistantConfig.model_validate_json(raw)
    sched = cfg.backup_schedule
    if not sched.enabled or not sched.days or not cfg.url or not cfg.token:
        return
    slot = svc.last_slot(BackupSchedule(enabled=sched.enabled, days=sched.days, time=sched.time), now)
    done = parse_time(sched.last_scheduled_at)
    if not slot or now - slot >= CATCH_UP_FOR or (done and done >= slot):
        return
    try:
        await ha.create_backup(cfg, name=f"HomeOrch Scheduled {slot.strftime('%Y-%m-%d')}")
    except Exception as exc:  # noqa: BLE001
        logger.warning("Scheduled Home Assistant backup failed: %s", exc)
    fresh_raw = await db.get_setting("homeassistant")
    fresh = HomeAssistantConfig.model_validate_json(fresh_raw) if fresh_raw else cfg
    fresh.backup_schedule.last_scheduled_at = slot.isoformat(timespec="seconds")
    await db.save_setting("homeassistant", fresh.model_dump_json())


async def tick(now: Optional[datetime] = None) -> None:
    now = now or datetime.now().astimezone()
    for job in await db.list_backups("backup_jobs"):
        if not job.schedule.enabled:
            continue
        slot = svc.last_slot(job.schedule, now)
        done = parse_time(job.last_scheduled_at)
        if not slot or now - slot >= CATCH_UP_FOR or (done and done >= slot):
            continue
        try:
            active = await svc.start_backup(job, "schedule")
        except svc.BackupBusyError:
            continue  # try again on the next tick
        except Exception as exc:  # noqa: BLE001 - one bad job must not stop the others
            logger.warning("Scheduled backup %s couldn't start: %s", job.name, exc)
            await svc.notify(f"Backup failed: {job.name}", f"The scheduled backup couldn't start: {exc}",
                             f"homeorch_backup_{job.id}")
            active = None
        # Handled for this slot even when it failed: a failure is reported, not retried.
        fresh = await db.get_backup("backup_jobs", job.id)
        if fresh:
            fresh.last_scheduled_at = slot.isoformat(timespec="seconds")
            await db.save_backup("backup_jobs", fresh)
        if active:
            await active.done.wait()
    await _tick_homeassistant(now)


async def run_forever() -> None:
    await asyncio.sleep(30)  # let start-up finish first
    while True:
        try:
            await tick()
        except Exception:  # noqa: BLE001
            logger.exception("Backup scheduler tick failed")
        await asyncio.sleep(TICK_SECONDS)

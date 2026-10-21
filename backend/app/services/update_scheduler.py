"""
Nightly OS update checks and installs in each node's maintenance window.

Runs inside HomeOrch, so nothing happens while HomeOrch is stopped. A window that was
missed (HomeOrch was off) is caught up within a day, but without a reboot unless the
catch-up still falls inside the window. Nodes are handled one at a time.

Window times use the container's local time zone (set ``TZ`` for the container).
"""
import asyncio
import logging
from datetime import datetime, timedelta
from typing import Optional

from app import database as db
from app.models import UpdatePolicy
from app.services import update_service as svc

logger = logging.getLogger(__name__)

WEEKDAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
CHECK_EVERY = timedelta(hours=23)
WINDOW_LENGTH = timedelta(hours=3)
CATCH_UP_FOR = timedelta(hours=24)
TICK_SECONDS = 300


def last_window_start(policy: UpdatePolicy, now: datetime) -> Optional[datetime]:
    """Start of the most recent maintenance window at or before ``now`` (within a week)."""
    hour, minute = (int(x) for x in policy.window_start.split(":"))
    for days_back in range(8):
        day = now - timedelta(days=days_back)
        if WEEKDAYS[day.weekday()] not in policy.window_days:
            continue
        start = day.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if start <= now:
            return start
    return None


async def tick(now: Optional[datetime] = None) -> None:
    now = now or datetime.now().astimezone()
    for node in await db.get_all_nodes():
        eligible, _ = svc.eligibility(node)
        if not eligible or svc.is_busy(node.id):
            continue
        state = await db.get_update_state(node.id)
        policy = state.policy
        if policy.mode == "manual":
            continue

        try:
            if policy.mode == "install":
                start = last_window_start(policy, now)
                done = svc.parse_time(state.last_scheduled_apply)
                if start and now - start < CATCH_UP_FOR and (done is None or done < start):
                    in_window = now < start + WINDOW_LENGTH
                    active = await svc.start_apply(
                        node, "schedule", allow_reboot=in_window and policy.auto_reboot == "if_required")
                    await active.done.wait()
                    # Marked done for this window even when it failed: a failure is reported, not retried.
                    state = await db.get_update_state(node.id)
                    state.last_scheduled_apply = now.isoformat(timespec="seconds")
                    await db.save_update_state(state)
                    continue

            last = svc.parse_time(state.last_check)
            if last is None or now - last >= CHECK_EVERY:
                state = await svc.run_check(node, "schedule")
        except svc.UpdateBusyError:
            continue
        except Exception:  # noqa: BLE001 - one bad node must not stop the others
            logger.exception("Scheduled update work failed for %s", node.name)
            continue

        await _nag_about_security(node.name, node.id, state, now)


async def _nag_about_security(node_name: str, node_id: str, state, now: datetime) -> None:
    since = svc.parse_time(state.security_since)
    nagged = svc.parse_time(state.security_notified_at)
    if not since or now - since < svc.SECURITY_NAG_AFTER:
        return
    if nagged and now - nagged < svc.SECURITY_NAG_AFTER:
        return
    sent = await svc.notify(
        f"Security updates waiting on {node_name}",
        f"{state.security_pending} security update(s) have been pending on {node_name} for over "
        f"{svc.SECURITY_NAG_AFTER.days} days. Install them from HomeOrch's Updates tab.",
        f"homeorch_security_{node_id}",
    )
    if sent:
        fresh = await db.get_update_state(node_id)
        fresh.security_notified_at = db.now_iso()
        await db.save_update_state(fresh)


async def run_forever() -> None:
    await asyncio.sleep(60)  # let start-up finish first
    while True:
        try:
            await tick()
        except Exception:  # noqa: BLE001
            logger.exception("Update scheduler tick failed")
        await asyncio.sleep(TICK_SECONDS)

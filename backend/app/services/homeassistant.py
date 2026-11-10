"""
Home Assistant OS running as a libvirt VM on a node.

The VM is controlled with ``virsh`` over the node's executor (the SSH user must be
in the ``libvirt`` group, so no sudo is needed). Health, updates and backups use
Home Assistant's REST API with a long-lived access token.
"""
import ipaddress
import re
import shlex
import xml.etree.ElementTree as ET
from typing import Any, AsyncIterator, Dict, List, Optional, Set

import httpx

from app.models import HomeAssistantConfig, Node
from app.services import executor as ex

VIRSH = "virsh -c qemu:///system"
# destroy = force off (pull the plug).
VM_ACTIONS = {"start", "shutdown", "reboot", "destroy"}
UPDATE_ENTITY_RE = re.compile(r"^update\.[a-z0-9_]+$")
USB_ID_RE = re.compile(r"^[0-9a-f]{4}:[0-9a-f]{4}$")
BACKUP_SLUG_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
LSUSB_RE = re.compile(r"^Bus \d+ Device \d+: ID ([0-9a-fA-F]{4}:[0-9a-fA-F]{4})\s*(.*)$")
UPDATE_FEATURE_BACKUP = 8  # homeassistant.components.update.UpdateEntityFeature.BACKUP

# Tests swap this for an httpx.MockTransport.
transport: Optional[httpx.AsyncBaseTransport] = None


class HomeAssistantError(Exception):
    def __init__(self, detail: str, status_code: int = 502):
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


# ---------------------------------------------------------------------------
# VM (virsh)
# ---------------------------------------------------------------------------

def parse_dominfo(output: str) -> Dict[str, Any]:
    info = {k.strip(): v.strip() for k, v in (line.split(":", 1) for line in output.splitlines() if ":" in line)}
    memory = info.get("Max memory", "").split()
    return {
        "state": info.get("State", "unknown"),
        "vcpus": int(info["CPU(s)"]) if info.get("CPU(s)", "").isdigit() else None,
        "memory_mb": int(memory[0]) // 1024 if memory and memory[0].isdigit() else None,
        "autostart": info.get("Autostart") == "enable",
    }


def vm_info(node: Node, vm_name: str) -> Dict[str, Any]:
    with ex.get_executor(node) as executor:
        res = executor.run(f"{VIRSH} dominfo {shlex.quote(vm_name)}")
    if not res.ok:
        raise HomeAssistantError(f"virsh dominfo {vm_name} failed: {(res.stderr or res.stdout).strip()[:500]}")
    return parse_dominfo(res.stdout)


def vm_action(node: Node, vm_name: str, action: str) -> str:
    if action not in VM_ACTIONS:
        raise HomeAssistantError(f"Unsupported VM action: {action}", 400)
    with ex.get_executor(node) as executor:
        res = executor.run(f"{VIRSH} {action} {shlex.quote(vm_name)}", timeout=60)
    if not res.ok:
        raise HomeAssistantError(f"virsh {action} failed: {(res.stderr or res.stdout).strip()[:500]}", 400)
    return res.stdout.strip()


# ---------------------------------------------------------------------------
# USB passthrough (e.g. a Bluetooth dongle for Govee sensors / BLE lights)
# ---------------------------------------------------------------------------

def parse_lsusb(output: str) -> List[Dict[str, str]]:
    # shortcut: devices are matched by vendor:product, so two identical dongles show (and attach) as one.
    devices: Dict[str, str] = {}
    for line in output.splitlines():
        m = LSUSB_RE.match(line.strip())
        if m:
            devices.setdefault(m.group(1).lower(), m.group(2).strip())
    # Root hubs (vendor 1d6b) can't be passed through.
    return [{"id": i, "name": n} for i, n in devices.items() if not i.startswith("1d6b:")]


def parse_attached_usb(domain_xml: str) -> Set[str]:
    attached = set()
    for src in ET.fromstring(domain_xml).iterfind("./devices/hostdev[@type='usb']/source"):
        vendor, product = src.find("vendor"), src.find("product")
        if vendor is not None and product is not None:
            attached.add(f"{int(vendor.get('id'), 16):04x}:{int(product.get('id'), 16):04x}")
    return attached


def usb_devices(node: Node, vm_name: str) -> List[Dict[str, Any]]:
    with ex.get_executor(node) as executor:
        host = executor.run("lsusb")
        xml = executor.run(f"{VIRSH} dumpxml {shlex.quote(vm_name)}")
    if not host.ok:
        raise HomeAssistantError(f"lsusb failed on {node.name} (install usbutils): {(host.stderr or host.stdout).strip()[:300]}")
    if not xml.ok:
        raise HomeAssistantError(f"virsh dumpxml {vm_name} failed: {(xml.stderr or xml.stdout).strip()[:500]}")
    attached = parse_attached_usb(xml.stdout)
    return [{**d, "attached": d["id"] in attached} for d in parse_lsusb(host.stdout)]


def usb_action(node: Node, vm_name: str, usb_id: str, action: str) -> str:
    if action not in ("attach", "detach") or not USB_ID_RE.match(usb_id):
        raise HomeAssistantError(f"Unsupported USB action: {action} {usb_id}", 400)
    vendor, product = usb_id.split(":")
    xml = (f'<hostdev mode="subsystem" type="usb" managed="yes"><source>'
           f'<vendor id="0x{vendor}"/><product id="0x{product}"/></source></hostdev>')
    # --persistent also applies to the running VM, and keeps the device across VM restarts.
    cmd = f"printf '%s' {shlex.quote(xml)} | {VIRSH} {action}-device {shlex.quote(vm_name)} /dev/stdin --persistent"
    with ex.get_executor(node) as executor:
        res = executor.run(cmd, timeout=30)
    if not res.ok:
        raise HomeAssistantError(f"virsh {action}-device failed: {(res.stderr or res.stdout).strip()[:500]}", 400)
    return f"{'Attached' if action == 'attach' else 'Detached'} USB device {usb_id} {'to' if action == 'attach' else 'from'} {vm_name}."


# ---------------------------------------------------------------------------
# Home Assistant REST API
# ---------------------------------------------------------------------------

async def _request(cfg: HomeAssistantConfig, method: str, path: str, *, json: Any = None,
                   timeout: float = 10.0, timeout_ok: bool = False) -> Any:
    if not cfg.url or not cfg.token:
        raise HomeAssistantError("Set the Home Assistant URL and access token first.", 400)
    try:
        async with httpx.AsyncClient(base_url=cfg.url.rstrip("/"), timeout=timeout, transport=transport,
                                     headers={"Authorization": f"Bearer {cfg.token}"}) as client:
            res = await client.request(method, path, json=json)
    except httpx.ReadTimeout:
        if timeout_ok:
            return None
        raise HomeAssistantError(f"Home Assistant at {cfg.url} did not answer in time.")
    except httpx.HTTPError as exc:
        raise HomeAssistantError(f"Can't reach Home Assistant at {cfg.url} ({type(exc).__name__}).")
    if res.status_code in (401, 403):
        # Never pass HA's 401 through: the dashboard would read it as HomeOrch's own login prompt.
        raise HomeAssistantError("Home Assistant rejected the access token. Create a new long-lived token "
                                 "in HA (your profile -> Security) and save it here.")
    if res.status_code >= 400:
        raise HomeAssistantError(f"Home Assistant returned {res.status_code}: {res.text.strip()[:300]}")
    return res.json()


async def ha_status(cfg: HomeAssistantConfig) -> Dict[str, Any]:
    """Version and pending updates. Never raises: problems are reported in ``error``."""
    try:
        config = await _request(cfg, "GET", "/api/config")
        states = await _request(cfg, "GET", "/api/states")
    except HomeAssistantError as exc:
        return {"reachable": False, "error": exc.detail}
    updates = []
    for s in states:
        if not s["entity_id"].startswith("update.") or s.get("state") != "on":
            continue
        attrs = s.get("attributes", {})
        updates.append({
            "entity_id": s["entity_id"],
            "title": attrs.get("title") or attrs.get("friendly_name") or s["entity_id"],
            "installed_version": attrs.get("installed_version"),
            "latest_version": attrs.get("latest_version"),
            "in_progress": bool(attrs.get("in_progress")),
            "release_url": attrs.get("release_url"),
        })
    return {
        "reachable": True,
        "error": None,
        "version": config.get("version"),
        "location_name": config.get("location_name"),
        "state": config.get("state"),
        "safe_mode": bool(config.get("safe_mode")),
        "updates": updates,
    }


async def _call_service(cfg: HomeAssistantConfig, domain: str, service: str, data: dict, what: str) -> str:
    # shortcut: HA answers a service call only when it finishes (backups take minutes, a Core
    # update restarts HA), so a read timeout means "still running"; failures after that only show in HA.
    done = await _request(cfg, "POST", f"/api/services/{domain}/{service}", json=data, timeout=15.0, timeout_ok=True)
    return f"{what} finished." if done is not None else f"{what} started; it keeps running in Home Assistant."


async def install_update(cfg: HomeAssistantConfig, entity_id: str) -> str:
    if not UPDATE_ENTITY_RE.match(entity_id):
        raise HomeAssistantError(f"Not an update entity: {entity_id}", 400)
    state = await _request(cfg, "GET", f"/api/states/{entity_id}")
    attrs = state.get("attributes", {})
    data: Dict[str, Any] = {"entity_id": entity_id}
    if int(attrs.get("supported_features") or 0) & UPDATE_FEATURE_BACKUP:
        data["backup"] = True  # same as HA's own "create backup before updating" default
    return await _call_service(cfg, "update", "install", data, f"Update of {attrs.get('title') or entity_id}")


async def create_backup(cfg: HomeAssistantConfig, name: str = "") -> str:
    payload: Dict[str, Any] = {"name": name.strip()} if name and name.strip() else {}
    msg = await _call_service(cfg, "hassio", "backup_full", payload, "Full backup")
    keep = cfg.backup_schedule.keep_last
    if keep > 0 and msg.endswith("finished."):
        try:
            pruned = await prune_backups(cfg, keep)
            if pruned["deleted"]:
                msg = f"{msg} Pruned {len(pruned['deleted'])} old backup(s)."
        except HomeAssistantError:
            pass
    return msg


def _parse_backup(raw: Dict[str, Any]) -> Dict[str, Any]:
    size_mb = raw.get("size")
    if size_mb is None and raw.get("size_bytes") is not None:
        size_mb = float(raw["size_bytes"]) / (1024 * 1024)
    return {
        "slug": str(raw.get("slug") or ""),
        "name": str(raw.get("name") or raw.get("slug") or "Backup"),
        "date": str(raw.get("date") or ""),
        "type": str(raw.get("type") or "full"),
        "size_mb": round(float(size_mb or 0.0), 1),
        "compressed": bool(raw.get("compressed", True)),
        "protected": bool(raw.get("protected", False)),
    }


async def list_backups(cfg: HomeAssistantConfig) -> List[Dict[str, Any]]:
    res = await _request(cfg, "GET", "/api/hassio/backups")
    inner = res.get("data", res) if isinstance(res, dict) else {}
    items = inner.get("backups", []) if isinstance(inner, dict) else []
    parsed = [_parse_backup(b) for b in items if isinstance(b, dict) and b.get("slug")]
    return sorted(parsed, key=lambda b: b["date"], reverse=True)


async def delete_backup(cfg: HomeAssistantConfig, slug: str) -> str:
    if not BACKUP_SLUG_RE.match(slug):
        raise HomeAssistantError(f"Invalid backup slug: {slug}", 400)
    await _request(cfg, "DELETE", f"/api/hassio/backups/{slug}")
    return f"Deleted backup {slug}."


async def prune_backups(cfg: HomeAssistantConfig, keep_last: int) -> Dict[str, Any]:
    if keep_last < 1:
        raise HomeAssistantError("keep_last must be at least 1.", 400)
    backups = await list_backups(cfg)
    to_delete = backups[keep_last:]
    deleted: List[str] = []
    for b in to_delete:
        await delete_backup(cfg, b["slug"])
        deleted.append(b["slug"])
    kept = len(backups) - len(deleted)
    message = (f"Pruned {len(deleted)} old backup(s); kept the {kept} newest."
               if deleted else f"Nothing to prune ({kept} backup(s), keeping up to {keep_last}).")
    return {"deleted": deleted, "kept": kept, "message": message}


async def download_backup(cfg: HomeAssistantConfig, slug: str) -> AsyncIterator[bytes]:
    if not BACKUP_SLUG_RE.match(slug):
        raise HomeAssistantError(f"Invalid backup slug: {slug}", 400)
    if not cfg.url or not cfg.token:
        raise HomeAssistantError("Set the Home Assistant URL and access token first.", 400)
    async with httpx.AsyncClient(base_url=cfg.url.rstrip("/"), timeout=120.0, transport=transport,
                                 headers={"Authorization": f"Bearer {cfg.token}"}) as client:
        async with client.stream("GET", f"/api/hassio/backups/{slug}/download") as res:
            if res.status_code in (401, 403):
                raise HomeAssistantError("Home Assistant rejected the access token.")
            if res.status_code >= 400:
                body = await res.aread()
                raise HomeAssistantError(f"Home Assistant returned {res.status_code}: {body.decode('utf-8', 'replace').strip()[:300]}")
            async for chunk in res.aiter_bytes(chunk_size=65536):
                yield chunk


# ---------------------------------------------------------------------------
# Dashboard: entity states and a whitelist of service calls
# ---------------------------------------------------------------------------

TOGGLE = {"turn_on", "turn_off", "toggle"}
# Only these calls are proxied; anything else (e.g. shell_command, hassio) needs Home Assistant itself.
SERVICES: Dict[str, Set[str]] = {
    "light": TOGGLE, "switch": TOGGLE, "fan": TOGGLE, "input_boolean": TOGGLE,
    "automation": {"turn_on", "turn_off", "toggle", "trigger"},
    "scene": {"turn_on"}, "script": {"turn_on"},
    "media_player": {"turn_on", "turn_off", "media_play_pause", "media_stop", "media_next_track",
                     "media_previous_track", "volume_set", "volume_mute", "play_media"},
}
SERVICE_FIELDS = {"entity_id", "brightness_pct", "volume_level", "is_volume_muted",
                  "media_content_id", "media_content_type"}
ENTITY_ATTRS = ("brightness", "unit_of_measurement", "device_class", "supported_features", "entity_picture",
                "media_title", "media_artist", "app_name", "volume_level", "is_volume_muted",
                "temperature", "temperature_unit", "humidity", "wind_speed", "wind_speed_unit",
                "last_triggered", "mode")
SENSOR_DOMAINS = {"sensor", "binary_sensor", "weather"}
ENTITY_RE = re.compile(r"^([a-z_]+)\.[a-z0-9_]+$")


async def entities(cfg: HomeAssistantConfig) -> List[Dict[str, Any]]:
    states = await _request(cfg, "GET", "/api/states")
    out = []
    for s in states:
        domain = s["entity_id"].split(".", 1)[0]
        if domain not in SERVICES and domain not in SENSOR_DOMAINS:
            continue
        attrs = s.get("attributes", {})
        out.append({
            "entity_id": s["entity_id"],
            "domain": domain,
            "state": s.get("state"),
            "name": attrs.get("friendly_name") or s["entity_id"],
            "attributes": {k: attrs[k] for k in ENTITY_ATTRS if k in attrs},
        })
    return sorted(out, key=lambda e: e["name"].lower())


async def call_service(cfg: HomeAssistantConfig, domain: str, service: str, data: Dict[str, Any]) -> str:
    m = ENTITY_RE.match(str(data.get("entity_id", "")))
    if service not in SERVICES.get(domain, ()) or not m or m.group(1) != domain or set(data) - SERVICE_FIELDS:
        raise HomeAssistantError(f"Unsupported call: {domain}.{service} {sorted(data)}", 400)
    await _request(cfg, "POST", f"/api/services/{domain}/{service}", json=data)
    return f"Called {domain}.{service} on {data['entity_id']}."


# ---------------------------------------------------------------------------
# Smart Automations (curated for this homelab's entities)
# ---------------------------------------------------------------------------

AUTOMATION_PRESETS: List[Dict[str, Any]] = [
    {
        "id": "homeorch_alectra_off_peak",
        "alias": "Alectra TOU Off-Peak & On-Peak Alerts",
        "category": "Energy",
        "description": "Notifies when Alectra Time-of-Use switches to Off-Peak (best for heavy appliances/EV) or On-Peak, with the current all-in rate.",
        "config": {
            "id": "homeorch_alectra_off_peak",
            "alias": "Alectra TOU Off-Peak & On-Peak Alerts",
            "description": "Managed by HomeOrch: alerts on Alectra TOU period transitions.",
            "mode": "single",
            "trigger": [
                {
                    "platform": "state",
                    "entity_id": "sensor.alectra_utilities_corporation_powerstream_rate_zone_residential_active_peak",
                }
            ],
            "condition": [
                {
                    "condition": "template",
                    "value_template": "{{ trigger.to_state.state | lower in ['off-peak', 'off_peak', 'on-peak', 'on_peak'] }}",
                }
            ],
            "action": [
                {
                    "service": "persistent_notification.create",
                    "data": {
                        "notification_id": "homeorch_alectra_tou",
                        "title": "Electricity Period: {{ states('sensor.alectra_utilities_corporation_powerstream_rate_zone_residential_active_peak') }}",
                        "message": "Current all-in rate: {{ states('sensor.alectra_utilities_corporation_powerstream_rate_zone_residential_current_all_in_rate') }} {{ state_attr('sensor.alectra_utilities_corporation_powerstream_rate_zone_residential_current_all_in_rate', 'unit_of_measurement') or '$/kWh' }}. Next change at {{ states('sensor.alectra_utilities_corporation_powerstream_rate_zone_residential_next_peak_starts') }}.",
                    },
                }
            ],
        },
    },
    {
        "id": "homeorch_barrie_weather_alert",
        "alias": "Barrie Weather Warning & Air Quality Alert",
        "category": "Weather",
        "description": "Alerts immediately when Environment Canada posts a Barrie warning, watch, or advisory, or when AQHI reaches 7+.",
        "config": {
            "id": "homeorch_barrie_weather_alert",
            "alias": "Barrie Weather Warning & Air Quality Alert",
            "description": "Managed by HomeOrch: Environment Canada Barrie alerts & high AQHI notifications.",
            "mode": "single",
            "trigger": [
                {
                    "platform": "state",
                    "entity_id": [
                        "sensor.barrie_warnings",
                        "sensor.barrie_watches",
                        "sensor.barrie_advisories",
                    ],
                },
                {
                    "platform": "numeric_state",
                    "entity_id": "sensor.barrie_aqhi",
                    "above": 6,
                },
            ],
            "condition": [
                {
                    "condition": "template",
                    "value_template": "{{ trigger.to_state.state not in ['0', 'unknown', 'unavailable', 'none', 'None', ''] }}",
                }
            ],
            "action": [
                {
                    "service": "persistent_notification.create",
                    "data": {
                        "notification_id": "homeorch_barrie_weather_alert",
                        "title": "Barrie Weather / AQHI Alert",
                        "message": "{{ trigger.to_state.attributes.friendly_name or trigger.entity_id }}: {{ trigger.to_state.state }} (Temp: {{ states('sensor.barrie_temperature') }}°C, AQHI: {{ states('sensor.barrie_aqhi') }}).",
                    },
                }
            ],
        },
    },
    {
        "id": "homeorch_sunset_welcome_lights",
        "alias": "Sunset & Evening Arrival Warm Lighting",
        "category": "Lighting",
        "description": "Turns on the Den light at 60% warm brightness 20 minutes before sunset when Ruwi or Sathya is home, or when arriving home after sunset.",
        "config": {
            "id": "homeorch_sunset_welcome_lights",
            "alias": "Sunset & Evening Arrival Warm Lighting",
            "description": "Managed by HomeOrch: cozy evening lighting for the Den.",
            "mode": "single",
            "trigger": [
                {
                    "platform": "sun",
                    "event": "sunset",
                    "offset": "-00:20:00",
                },
                {
                    "platform": "state",
                    "entity_id": ["person.ruwi", "person.sathya"],
                    "to": "home",
                },
            ],
            "condition": [
                {
                    "condition": "or",
                    "conditions": [
                        {"condition": "state", "entity_id": "person.ruwi", "state": "home"},
                        {"condition": "state", "entity_id": "person.sathya", "state": "home"},
                    ],
                },
                {
                    "condition": "sun",
                    "after": "sunset",
                    "after_offset": "-00:25:00",
                },
            ],
            "action": [
                {
                    "service": "light.turn_on",
                    "target": {"entity_id": "light.den_light_bulb"},
                    "data": {"brightness_pct": 60},
                }
            ],
        },
    },
    {
        "id": "homeorch_away_all_off",
        "alias": "Away Mode Auto All-Off",
        "category": "Presence",
        "description": "Runs the All Off script automatically when both Ruwi and Sathya have been away from home for 10 minutes.",
        "config": {
            "id": "homeorch_away_all_off",
            "alias": "Away Mode Auto All-Off",
            "description": "Managed by HomeOrch: turns off lights and media when everyone is away.",
            "mode": "single",
            "trigger": [
                {
                    "platform": "state",
                    "entity_id": ["person.ruwi", "person.sathya"],
                    "to": "not_home",
                    "for": "00:10:00",
                }
            ],
            "condition": [
                {"condition": "state", "entity_id": "person.ruwi", "state": "not_home"},
                {"condition": "state", "entity_id": "person.sathya", "state": "not_home"},
            ],
            "action": [
                {
                    "service": "script.turn_on",
                    "target": {"entity_id": "script.all_off"},
                }
            ],
        },
    },
    {
        "id": "homeorch_low_battery_and_ink",
        "alias": "Low Battery & Canon Printer Ink Guard",
        "category": "Maintenance",
        "description": "Alerts when the Govee thermometer battery drops below 20%, Pixel 10 Pro drops below 15% at home, or Canon TS3420 ink drops below 15%.",
        "config": {
            "id": "homeorch_low_battery_and_ink",
            "alias": "Low Battery & Canon Printer Ink Guard",
            "description": "Managed by HomeOrch: low battery and printer ink notifications.",
            "mode": "queued",
            "trigger": [
                {
                    "platform": "numeric_state",
                    "entity_id": "sensor.h5179_d418_battery",
                    "below": 20,
                },
                {
                    "platform": "numeric_state",
                    "entity_id": "sensor.pixel_10_pro_battery_level",
                    "below": 15,
                },
                {
                    "platform": "numeric_state",
                    "entity_id": [
                        "sensor.canon_ts3420_black",
                        "sensor.canon_ts3420_color",
                    ],
                    "below": 15,
                },
            ],
            "action": [
                {
                    "service": "persistent_notification.create",
                    "data": {
                        "notification_id": "homeorch_low_level_{{ trigger.entity_id | replace('.', '_') }}",
                        "title": "Low Battery / Ink: {{ trigger.to_state.attributes.friendly_name or trigger.entity_id }}",
                        "message": "{{ trigger.to_state.attributes.friendly_name or trigger.entity_id }} is down to {{ trigger.to_state.state }}%.",
                    },
                }
            ],
        },
    },
    {
        "id": "homeorch_workspace_comfort",
        "alias": "Workspace Climate & Humidity Guard",
        "category": "Climate",
        "description": "Alerts when workspace humidity drops below 30%, rises above 65%, or temperature exceeds 27°C for 15 minutes.",
        "config": {
            "id": "homeorch_workspace_comfort",
            "alias": "Workspace Climate & Humidity Guard",
            "description": "Managed by HomeOrch: monitors workspace temperature and humidity comfort bounds.",
            "mode": "single",
            "trigger": [
                {
                    "platform": "numeric_state",
                    "entity_id": "sensor.workspace_thermometer_humidity",
                    "below": 30,
                    "for": "00:15:00",
                },
                {
                    "platform": "numeric_state",
                    "entity_id": "sensor.workspace_thermometer_humidity",
                    "above": 65,
                    "for": "00:15:00",
                },
                {
                    "platform": "numeric_state",
                    "entity_id": "sensor.workspace_thermometer_temperature",
                    "above": 27,
                    "for": "00:15:00",
                },
            ],
            "action": [
                {
                    "service": "persistent_notification.create",
                    "data": {
                        "notification_id": "homeorch_workspace_comfort",
                        "title": "Workspace Climate Notice",
                        "message": "Workspace is at {{ states('sensor.workspace_thermometer_temperature') }}°C and {{ states('sensor.workspace_thermometer_humidity') }}% humidity.",
                    },
                }
            ],
        },
    },
]


async def list_automation_presets(cfg: HomeAssistantConfig) -> List[Dict[str, Any]]:
    by_id: Dict[str, Dict[str, Any]] = {}
    by_alias: Dict[str, Dict[str, Any]] = {}
    if cfg.url and cfg.token:
        try:
            states = await _request(cfg, "GET", "/api/states")
            for s in states:
                if not s["entity_id"].startswith("automation."):
                    continue
                attrs = s.get("attributes", {})
                if attrs.get("id"):
                    by_id[str(attrs["id"])] = s
                if attrs.get("friendly_name"):
                    by_alias[str(attrs["friendly_name"]).lower()] = s
                by_id[s["entity_id"].split(".", 1)[1]] = s
        except HomeAssistantError:
            pass
    out = []
    for p in AUTOMATION_PRESETS:
        match = by_id.get(p["id"]) or by_alias.get(p["alias"].lower())
        out.append({
            "id": p["id"],
            "alias": p["alias"],
            "category": p["category"],
            "description": p["description"],
            "installed": match is not None,
            "entity_id": match["entity_id"] if match else None,
            "state": match.get("state") if match else None,
        })
    return out


async def install_automation_presets(cfg: HomeAssistantConfig, preset_ids: Optional[List[str]] = None) -> Dict[str, Any]:
    by_id = {p["id"]: p for p in AUTOMATION_PRESETS}
    ids = preset_ids or [p["id"] for p in AUTOMATION_PRESETS]
    unknown = [i for i in ids if i not in by_id]
    if unknown:
        raise HomeAssistantError(f"Unknown automation preset(s): {', '.join(unknown)}", 400)
    installed: List[str] = []
    for pid in ids:
        preset = by_id[pid]
        await _request(cfg, "POST", f"/api/config/automation/config/{pid}", json=preset["config"])
        installed.append(preset["alias"])
    await _request(cfg, "POST", "/api/services/automation/reload", json={}, timeout_ok=True)
    return {
        "installed": ids,
        "message": f"Installed {len(installed)} automation(s) in Home Assistant: {', '.join(installed)}.",
    }


async def _run_flow(cfg: HomeAssistantConfig, handler: str, data: Dict[str, Any]) -> Dict[str, Any]:
    """Start an integration's config flow and answer its first form with ``data``."""
    flow = await _request(cfg, "POST", "/api/config/config_entries/flow", json={"handler": handler})
    if flow.get("type") == "form":
        flow = await _request(cfg, "POST", f"/api/config/config_entries/flow/{flow['flow_id']}", json=data)
    return flow


async def setup_cast(cfg: HomeAssistantConfig, known_hosts: List[str]) -> str:
    """Add HA's Google Cast integration. known_hosts helps when mDNS can't reach the VM (NAT networking)."""
    for host in known_hosts:
        try:
            ipaddress.ip_address(host)
        except ValueError:
            raise HomeAssistantError(f"Not an IP address: {host}", 400)
    flow = await _run_flow(cfg, "cast", {"known_hosts": known_hosts})
    if flow.get("type") == "create_entry":
        return "Google Cast is set up. Your Chromecasts appear under Media within a minute."
    if flow.get("reason") in ("single_instance_allowed", "already_configured", "already_in_progress"):
        # shortcut: known hosts of an existing Cast entry live in its options flow; edit them in HA.
        return ("Google Cast is already set up in Home Assistant. Chromecasts on the network are found "
                "automatically; to add one by IP, use Settings -> Devices -> Google Cast -> Configure in HA.")
    raise HomeAssistantError(f"Home Assistant couldn't set up Google Cast: "
                             f"{flow.get('reason') or flow.get('errors') or flow.get('type')}")


async def setup_environment_canada(cfg: HomeAssistantConfig) -> str:
    """Add HA's Environment Canada weather integration for the station nearest HA's home location."""
    # shortcut: no station/lat/long input, HA defaults to its home location; pick another station in HA if needed.
    flow = await _run_flow(cfg, "environment_canada", {})
    if flow.get("type") == "create_entry":
        return "Environment Canada is set up. Weather for your home location appears here within a minute."
    if flow.get("reason") == "already_configured":
        return "Environment Canada is already set up in Home Assistant."
    raise HomeAssistantError(f"Home Assistant couldn't set up Environment Canada: "
                             f"{flow.get('reason') or flow.get('errors') or flow.get('type')}")

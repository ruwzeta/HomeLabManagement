import json

import httpx
import pytest

from app.services import executor as ex
from app.services import homeassistant as ha

DOMINFO = """Id:             3
Name:           haos
UUID:           1b7c0a8e-0000-4000-8000-000000000000
OS Type:        hvm
State:          running
CPU(s):         2
CPU time:       43.1s
Max memory:     2097152 KiB
Used memory:    2097152 KiB
Persistent:     yes
Autostart:      enable
"""

STATES = [
    {"entity_id": "update.home_assistant_core_update", "state": "on",
     "attributes": {"title": "Home Assistant Core", "installed_version": "2026.10.1",
                    "latest_version": "2026.10.2", "in_progress": False, "supported_features": 11}},
    {"entity_id": "update.home_assistant_operating_system_update", "state": "off",
     "attributes": {"title": "Home Assistant Operating System"}},
    {"entity_id": "light.kitchen", "state": "on", "attributes": {}},
]


@pytest.fixture
def hass(monkeypatch):
    """Installs a fake Home Assistant; returns the requests it received and a mutable 'mode'."""
    class Seen(list):
        mode = {"auth": True, "slow": False}

    seen = Seen()

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if not seen.mode["auth"]:
            return httpx.Response(401, text="401: Unauthorized")
        path = request.url.path
        if path == "/api/config":
            return httpx.Response(200, json={"version": "2026.10.1", "location_name": "Home", "state": "RUNNING"})
        if path == "/api/states":
            return httpx.Response(200, json=STATES)
        if path == "/api/states/update.home_assistant_core_update":
            return httpx.Response(200, json=STATES[0])
        if path == "/api/config/config_entries/flow":
            return httpx.Response(200, json=seen.mode.get("flow", {"type": "form", "flow_id": "abc123", "step_id": "config"}))
        if path == "/api/config/config_entries/flow/abc123":
            return httpx.Response(200, json={"type": "create_entry"})
        if path.startswith("/api/services/"):
            if seen.mode["slow"]:
                raise httpx.ReadTimeout("still working", request=request)
            return httpx.Response(200, json=[])
        return httpx.Response(404, text="Not found")

    monkeypatch.setattr(ha, "transport", httpx.MockTransport(handler))
    return seen


@pytest.fixture
def configured(client):
    node = client.post("/api/nodes", json={"name": "Surface", "hostname": "10.0.0.178"}).json()
    res = client.put("/api/homeassistant/config",
                     json={"node_id": node["id"], "vm_name": "haos", "url": "http://10.0.0.178", "token": "tok"})
    assert res.status_code == 200
    return node


def test_token_is_write_only_and_kept_when_blank(client, configured, hass):
    cfg = client.get("/api/homeassistant/config").json()
    assert cfg["has_token"] is True and cfg["token"] is None and cfg["url"] == "http://10.0.0.178"

    res = client.put("/api/homeassistant/config", json={**cfg, "token": ""})
    assert res.json()["has_token"] is True
    client.get("/api/homeassistant/status")
    assert hass and all(r.headers["authorization"] == "Bearer tok" for r in hass)


def test_config_validation(client):
    assert client.put("/api/homeassistant/config", json={"vm_name": "haos; rm -rf /"}).status_code == 422
    assert client.put("/api/homeassistant/config", json={"url": "file:///etc/passwd"}).status_code == 422
    assert client.put("/api/homeassistant/config", json={"node_id": "node-missing"}).status_code == 404


def test_status_reports_vm_and_pending_updates(client, configured, hass, fake_executor):
    fake = fake_executor([(r"virsh -c qemu:///system dominfo haos$", ex.CommandResult(0, DOMINFO, ""))])
    data = client.get("/api/homeassistant/status").json()
    assert data["vm"] == {"error": None, "node_name": "Surface", "state": "running",
                          "vcpus": 2, "memory_mb": 2048, "autostart": True}
    assert data["ha"]["reachable"] is True and data["ha"]["version"] == "2026.10.1"
    assert [u["entity_id"] for u in data["ha"]["updates"]] == ["update.home_assistant_core_update"]
    assert fake.commands == ["virsh -c qemu:///system dominfo haos"]


def test_status_before_setup_never_errors(client):
    res = client.get("/api/homeassistant/status")
    assert res.status_code == 200
    data = res.json()
    assert "Choose the node" in data["vm"]["error"]
    assert data["ha"]["reachable"] is False and "access token" in data["ha"]["error"]


def test_rejected_token_is_not_a_homeorch_401(client, configured, hass, fake_executor):
    fake_executor([(r"dominfo", ex.CommandResult(1, "", "error: failed to get domain 'haos'"))])
    hass.mode["auth"] = False
    data = client.get("/api/homeassistant/status").json()
    assert "rejected the access token" in data["ha"]["error"]
    assert "failed to get domain" in data["vm"]["error"]
    res = client.post("/api/homeassistant/backups")
    assert res.status_code == 502 and "rejected the access token" in res.json()["detail"]


def test_vm_actions(client, configured, fake_executor):
    fake = fake_executor([(r"virsh .* start ", ex.CommandResult(1, "", "error: Domain is already active"))])
    assert client.post("/api/homeassistant/vm/shutdown").status_code == 200
    assert fake.commands[-1] == "virsh -c qemu:///system shutdown haos"
    res = client.post("/api/homeassistant/vm/start")
    assert res.status_code == 400 and "already active" in res.json()["detail"]
    assert client.post("/api/homeassistant/vm/undefine").status_code == 400
    assert len(fake.commands) == 2


LSUSB = """Bus 001 Device 001: ID 1d6b:0002 Linux Foundation 2.0 root hub
Bus 001 Device 003: ID 8087:0029 Intel Corp. AX200 Bluetooth
Bus 002 Device 002: ID 0BDA:8771 Realtek Semiconductor Corp. Bluetooth Radio
"""
DOMXML = """<domain type='kvm'><name>haos</name><devices>
<hostdev mode='subsystem' type='usb' managed='yes'><source><vendor id='0x0bda'/><product id='0x8771'/></source></hostdev>
<hostdev mode='subsystem' type='pci' managed='yes'><source><address domain='0x0000' bus='0x01' slot='0x00' function='0x0'/></source></hostdev>
</devices></domain>"""


def test_usb_list_marks_attached_devices(client, configured, fake_executor):
    fake_executor([(r"^lsusb$", ex.CommandResult(0, LSUSB, "")),
                   (r"dumpxml haos$", ex.CommandResult(0, DOMXML, ""))])
    assert client.get("/api/homeassistant/usb").json()["devices"] == [
        {"id": "8087:0029", "name": "Intel Corp. AX200 Bluetooth", "attached": False},
        {"id": "0bda:8771", "name": "Realtek Semiconductor Corp. Bluetooth Radio", "attached": True},
    ]


def test_usb_attach_and_validation(client, configured, fake_executor):
    fake = fake_executor([])
    res = client.post("/api/homeassistant/usb/8087:0029/attach")
    assert res.status_code == 200 and "Attached" in res.json()["message"]
    cmd = fake.commands[-1]
    assert "virsh -c qemu:///system attach-device haos /dev/stdin --persistent" in cmd
    assert '<vendor id="0x8087"/><product id="0x0029"/>' in cmd
    assert client.post("/api/homeassistant/usb/8087:0029;reboot/attach").status_code in (400, 404)
    assert client.post("/api/homeassistant/usb/8087:0029/undefine").status_code == 400
    assert len(fake.commands) == 1


def test_install_update_asks_for_backup_and_treats_timeout_as_started(client, configured, hass):
    hass.mode["slow"] = True
    res = client.post("/api/homeassistant/updates/update.home_assistant_core_update/install")
    assert res.status_code == 200 and "started" in res.json()["message"]
    call = next(r for r in hass if r.url.path == "/api/services/update/install")
    assert json.loads(call.content) == {"entity_id": "update.home_assistant_core_update", "backup": True}
    assert client.post("/api/homeassistant/updates/light.kitchen/install").status_code == 400


def test_create_backup(client, configured, hass):
    res = client.post("/api/homeassistant/backups")
    assert res.status_code == 200 and res.json()["message"] == "Full backup finished."
    assert any(r.url.path == "/api/services/hassio/backup_full" for r in hass)


def test_entities_keep_dashboard_domains_only(client, configured, hass):
    ents = client.get("/api/homeassistant/entities").json()["entities"]
    assert [e["entity_id"] for e in ents] == ["light.kitchen"]
    assert ents[0]["domain"] == "light" and ents[0]["state"] == "on"


def test_service_calls_are_whitelisted(client, configured, hass):
    ok = client.post("/api/homeassistant/services/media_player/volume_set",
                     json={"entity_id": "media_player.living_room", "volume_level": 0.4})
    assert ok.status_code == 200
    assert hass[-1].url.path == "/api/services/media_player/volume_set"
    assert json.loads(hass[-1].content) == {"entity_id": "media_player.living_room", "volume_level": 0.4}
    sent = len(hass)
    for domain, service, body in [
        ("hassio", "host_shutdown", {"entity_id": "hassio.x"}),          # domain not allowed
        ("light", "turn_on", {"entity_id": "switch.kitchen"}),           # entity of another domain
        ("light", "turn_on", {"entity_id": "light.kitchen", "x": 1}),    # unknown field
        ("light", "turn_on", {}),                                        # no entity
    ]:
        assert client.post(f"/api/homeassistant/services/{domain}/{service}", json=body).status_code == 400
    assert len(hass) == sent


def test_cast_setup(client, configured, hass):
    res = client.post("/api/homeassistant/cast/setup", json={"known_hosts": ["10.0.0.50"]})
    assert res.status_code == 200 and "set up" in res.json()["message"]
    assert json.loads(hass[-1].content) == {"known_hosts": ["10.0.0.50"]}
    hass.mode["flow"] = {"type": "abort", "reason": "single_instance_allowed"}
    assert "already set up" in client.post("/api/homeassistant/cast/setup", json={}).json()["message"]
    assert client.post("/api/homeassistant/cast/setup", json={"known_hosts": ["evil; rm"]}).status_code == 400


def test_environment_canada_setup(client, configured, hass):
    res = client.post("/api/homeassistant/weather/setup")
    assert res.status_code == 200 and "set up" in res.json()["message"]
    assert json.loads(hass[-2].content) == {"handler": "environment_canada"}
    assert json.loads(hass[-1].content) == {}
    hass.mode["flow"] = {"type": "abort", "reason": "already_configured"}
    assert "already set up" in client.post("/api/homeassistant/weather/setup").json()["message"]
    hass.mode["flow"] = {"type": "abort", "reason": "cannot_connect"}
    assert client.post("/api/homeassistant/weather/setup").status_code == 502

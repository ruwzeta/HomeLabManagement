import asyncio
import json
import subprocess
from datetime import datetime, timedelta, timezone

import pytest

from app import database as db
from app.models import UpdatePolicy
from app.services import os_updates as osu
from app.services import update_scheduler
from app.services.executor import CommandResult

APT_LIST = """Listing... Done
openssl/jammy-updates,jammy-security 3.0.2-0ubuntu1.15 amd64 [upgradable from: 3.0.2-0ubuntu1.14]
curl/jammy-updates 7.81.0-1ubuntu1.16 amd64 [upgradable from: 7.81.0-1ubuntu1.15]
"""
# What a user would type into the sudo prompt (built at runtime so secret scanners don't flag a fixture).
TYPED_PW = "-".join(["typed", "at", "prompt"])


def probe_output(uid=1000, pm="apt-get", helper=True, boot="boot-1"):
    return (f"UID={uid}\nPM={pm}\nOS=Ubuntu 22.04.4 LTS\nKERNEL=5.15.0-100-generic\nBOOT={boot}\n"
            f"HELPER={1 if helper else ''}\nRUNS={1 if helper else ''}\n")


@pytest.fixture(autouse=True)
def no_waits(monkeypatch):
    monkeypatch.setattr(osu, "sleep", lambda s: None)


def add_node(client, **extra):
    body = {"name": "media box", "hostname": "10.0.0.20", "ssh_user": "homelab", "os_type": "ubuntu", **extra}
    return client.post("/api/nodes", json=body).json()


def wait_run(client, run_id):
    return client.get(f"/api/updates/runs/{run_id}/stream").text


# ---------------------------------------------------------------------------
# Parsers
# ---------------------------------------------------------------------------

def test_parse_apt_upgradable():
    pkgs = osu.parse_apt_upgradable(APT_LIST)
    assert [(p.name, p.current_version, p.new_version, p.security) for p in pkgs] == [
        ("openssl", "3.0.2-0ubuntu1.14", "3.0.2-0ubuntu1.15", True),
        ("curl", "7.81.0-1ubuntu1.15", "7.81.0-1ubuntu1.16", False),
    ]


def test_parse_dnf_with_wrapped_names_and_security():
    out = ("\nkernel-core.x86_64              6.8.5-301.fc40          updates\n"
           "a-very-long-package-name-that-wraps.noarch\n"
           "                                1.2-3.fc40              updates\n"
           "Obsoleting Packages\nold.x86_64 1-1 updates\n")
    sec = "FEDORA-2024-1a2b3c  Important/Sec.  kernel-core-6.8.5-301.fc40.x86_64\n"
    pkgs = osu.parse_dnf_check_update(out, sec)
    assert [(p.name, p.new_version, p.security) for p in pkgs] == [
        ("kernel-core", "6.8.5-301.fc40", True),
        ("a-very-long-package-name-that-wraps", "1.2-3.fc40", False),
    ]


def test_parse_checkupdates():
    pkgs = osu.parse_checkupdates("linux 6.6.1.arch1-1 -> 6.6.2.arch1-1\nopenssl 3.2.0-1 -> 3.2.1-1\n", {"openssl"})
    assert [(p.name, p.current_version, p.new_version, p.security) for p in pkgs] == [
        ("linux", "6.6.1.arch1-1", "6.6.2.arch1-1", False),
        ("openssl", "3.2.0-1", "3.2.1-1", True),
    ]


def test_parse_probe():
    p = osu.parse_probe(probe_output(uid=0, pm="pacman"))
    assert (p.uid, p.pkg_manager, p.helper_ready, p.helper_version, p.sudo) == (0, "pacman", True, 1, "")
    p = osu.parse_probe("UID=1000\nPM=\nHELPER=\nRUNS=\n")
    assert (p.pkg_manager, p.helper_ready, p.helper, p.helper_version) == (None, False, f"sudo -n {osu.HELPER_PATH}", None)


# ---------------------------------------------------------------------------
# Helper script
# ---------------------------------------------------------------------------

def run_helper(*args):
    return subprocess.run(["bash", "-c", osu.HELPER_SCRIPT, "homeorch-update", *args],
                          capture_output=True, text=True)


def test_helper_script_syntax_and_guards():
    assert subprocess.run(["bash", "-n", "-c", osu.HELPER_SCRIPT]).returncode == 0
    assert run_helper("version").stdout.strip() == str(osu.HELPER_VERSION)
    assert run_helper("rm", "-rf", "/").returncode == 2
    bad = run_helper("apply", "nginx;reboot")
    assert bad.returncode == 2 and "invalid package name" in bad.stderr


def test_sudoers_rule_is_limited_to_the_helper():
    assert osu.sudoers_rule("homelab").splitlines()[-1] == f"homelab ALL=(root) NOPASSWD: {osu.HELPER_PATH}"
    with pytest.raises(osu.UpdateError):
        osu.sudoers_rule("bad user")


def test_policy_rejects_bad_package_names(client):
    node = add_node(client)
    res = client.put(f"/api/updates/nodes/{node['id']}/policy", json={"held_packages": ["docker-ce", "x;y"]})
    assert res.status_code == 422
    res = client.put(f"/api/updates/nodes/{node['id']}/policy",
                     json={"mode": "install", "held_packages": ["nvidia-driver-550", "docker-ce"]})
    assert res.json()["policy"]["held_packages"] == ["docker-ce", "nvidia-driver-550"]


# ---------------------------------------------------------------------------
# API flows with a fake node
# ---------------------------------------------------------------------------

def test_overview_marks_local_and_wsl_nodes_ineligible(client):
    add_node(client, name="wsl", os_type="windows_wsl")
    rows = {r["node_name"]: r for r in client.get("/api/updates").json()}
    assert rows["wsl"]["eligible"] is False
    local = next(r for r in rows.values() if r["node_id"] == "node-local")
    assert local["eligible"] is False
    assert client.post("/api/updates/nodes/node-local/check").status_code == 400


def test_check_records_pending_updates(client, fake_executor):
    node = add_node(client)
    fake = fake_executor([
        (r"PM=", CommandResult(0, probe_output(), "")),
        (r"homeorch-update refresh", CommandResult(0, "", "")),
        (r"apt list --upgradable", CommandResult(0, APT_LIST, "")),
        (r"reboot-required", CommandResult(0, "", "")),
    ])
    state = client.post(f"/api/updates/nodes/{node['id']}/check").json()
    assert (state["updates_pending"], state["security_pending"], state["reboot_required"]) == (2, 1, True)
    assert state["pkg_manager"] == "apt" and state["helper_ready"] is True
    assert state["security_since"]
    assert f"sudo -n {osu.HELPER_PATH} refresh" in fake.commands
    history = client.get("/api/updates/history", params={"node_id": node["id"]}).json()
    assert history[0]["kind"] == "check" and history[0]["status"] == "success"


def test_check_failure_is_recorded_not_raised(client, fake_executor):
    node = add_node(client)
    fake_executor([(r"PM=", CommandResult(0, "UID=1000\nPM=\n", ""))])
    state = client.post(f"/api/updates/nodes/{node['id']}/check").json()
    assert "No supported package manager" in state["last_check_error"]


def test_prepare_installs_helper_with_sudo_password(client, fake_executor):
    node = add_node(client)
    installed = {"done": False}

    def probe(_):
        return CommandResult(0, probe_output(helper=installed["done"]), "")

    def install(_):
        installed["done"] = True
        return CommandResult(0, "", "")

    fake = fake_executor([
        (r"PM=", probe),
        (r"^mktemp -d$", CommandResult(0, "/tmp/tmp.abc\n", "")),
        (r"^sudo -S", install),
    ])
    state = client.post(f"/api/updates/nodes/{node['id']}/prepare", json={"sudo_password": TYPED_PW}).json()
    assert state["helper_ready"] is True
    assert fake.files["/tmp/tmp.abc/pw"] == TYPED_PW + "\n"
    assert "NOPASSWD: /usr/local/sbin/homeorch-update" in fake.files["/tmp/tmp.abc/sudoers"]
    assert fake.files["/tmp/tmp.abc/homeorch-update"] == osu.HELPER_SCRIPT
    install_cmd = next(c for c in fake.commands if c.startswith("sudo -S"))
    assert TYPED_PW not in install_cmd and "visudo -cqf" in install_cmd
    assert fake.commands[-2] == "rm -rf /tmp/tmp.abc"


def test_prepare_wrong_password(client, fake_executor):
    node = add_node(client)
    fake_executor([
        (r"PM=", CommandResult(0, probe_output(helper=False), "")),
        (r"^mktemp -d$", CommandResult(0, "/tmp/tmp.abc\n", "")),
        (r"^sudo -S", CommandResult(1, "", "Sorry, try again.\nsudo: 1 incorrect password attempt")),
    ])
    res = client.post(f"/api/updates/nodes/{node['id']}/prepare", json={"sudo_password": TYPED_PW})
    assert res.status_code == 400 and "incorrect password" in res.json()["detail"]


def test_apply_needs_the_helper(client, fake_executor):
    node = add_node(client)
    fake_executor([(r"PM=", CommandResult(0, probe_output(helper=False), ""))])
    run = client.post(f"/api/updates/nodes/{node['id']}/apply").json()
    log = wait_run(client, run["run_id"])
    assert "Prepare for updates" in log
    assert client.get("/api/updates/history").json()[0]["status"] == "error"


def test_apply_installs_and_reboots(client, fake_executor):
    node = add_node(client)
    client.put(f"/api/updates/nodes/{node['id']}/policy", json={"held_packages": ["curl"]})
    rebooted = {"yes": False}

    def reboot(_):
        rebooted["yes"] = True
        return CommandResult(0, "Reboot scheduled.\n", "")

    fake = fake_executor([
        (r"PM=", lambda _: CommandResult(0, probe_output(boot="boot-2" if rebooted["yes"] else "boot-1"), "")),
        (r"pgrep", CommandResult(1, "", "")),
        (r"df -Pk", CommandResult(0, "/ 50000000\n/boot 400000\n", "")),
        (r"docker ps", CommandResult(0, "jellyfin\nradarr\n", "")),
        (r"apt list --upgradable", CommandResult(0, APT_LIST, "")),
        (r"homeorch-update apply", CommandResult(0, "Setting up openssl ...\n", "")),
        (r"reboot-required", lambda _: CommandResult(1 if rebooted["yes"] else 0, "", "")),
        (r"homeorch-update reboot", reboot),
        (r"boot_id", lambda _: CommandResult(0, "boot-2\n" if rebooted["yes"] else "boot-1\n", "")),
    ])
    run = client.post(f"/api/updates/nodes/{node['id']}/apply", params={"reboot": True}).json()
    log = wait_run(client, run["run_id"])
    assert "[SUCCESS]" in log and "Installed 1 update(s). Rebooted." in log
    assert f"sudo -n {osu.HELPER_PATH} apply curl 2>&1" in fake.commands
    state = client.get(f"/api/updates/nodes/{node['id']}").json()
    assert state["reboot_required"] is False and state["last_apply"]
    last = client.get("/api/updates/history").json()[0]
    assert (last["kind"], last["status"], [p["name"] for p in last["packages"]]) == ("apply", "success", ["openssl"])


def test_apply_without_reboot_permission_leaves_reboot_pending(client, fake_executor):
    node = add_node(client)
    fake = fake_executor([
        (r"PM=", CommandResult(0, probe_output(), "")),
        (r"pgrep", CommandResult(1, "", "")),
        (r"apt list --upgradable", CommandResult(0, APT_LIST, "")),
        (r"homeorch-update apply", CommandResult(0, "", "")),
        (r"reboot-required", CommandResult(0, "", "")),
    ])
    log = wait_run(client, client.post(f"/api/updates/nodes/{node['id']}/apply").json()["run_id"])
    assert "A reboot is still needed." in log
    assert not any("homeorch-update reboot" in c for c in fake.commands)
    assert client.get(f"/api/updates/nodes/{node['id']}").json()["reboot_required"] is True


def test_apply_stops_on_low_disk_space(client, fake_executor):
    node = add_node(client)
    fake = fake_executor([
        (r"PM=", CommandResult(0, probe_output(), "")),
        (r"pgrep", CommandResult(1, "", "")),
        (r"df -Pk", CommandResult(0, "/ 300000\n/boot 400000\n", "")),
    ])
    log = wait_run(client, client.post(f"/api/updates/nodes/{node['id']}/apply").json()["run_id"])
    assert "MB free on /" in log
    assert not any("homeorch-update apply" in c for c in fake.commands)


# ---------------------------------------------------------------------------
# Scheduler
# ---------------------------------------------------------------------------

def test_last_window_start():
    policy = UpdatePolicy(mode="install", window_days=["sun"], window_start="03:00")
    tz = timezone.utc
    # 2026-10-25 is a Sunday.
    assert update_scheduler.last_window_start(policy, datetime(2026, 10, 25, 4, 0, tzinfo=tz)) == \
        datetime(2026, 10, 25, 3, 0, tzinfo=tz)
    assert update_scheduler.last_window_start(policy, datetime(2026, 10, 25, 2, 0, tzinfo=tz)) == \
        datetime(2026, 10, 18, 3, 0, tzinfo=tz)


def test_scheduler_installs_in_window_and_checks_otherwise(client, fake_executor):
    node = add_node(client)
    client.put(f"/api/updates/nodes/{node['id']}/policy",
               json={"mode": "install", "window_days": ["sun"], "window_start": "03:00"})
    fake = fake_executor([
        (r"PM=", CommandResult(0, probe_output(), "")),
        (r"pgrep", CommandResult(1, "", "")),
        (r"apt list --upgradable", CommandResult(0, APT_LIST, "")),
        (r"reboot-required", CommandResult(1, "", "")),
    ])
    in_window = datetime(2026, 10, 25, 3, 10, tzinfo=timezone.utc)
    asyncio.run(update_scheduler.tick(in_window))
    assert any("homeorch-update apply" in c for c in fake.commands)
    state = client.get(f"/api/updates/nodes/{node['id']}").json()
    assert state["last_scheduled_apply"]

    # Same window again: nothing new is installed, but the nightly check runs once a day.
    fake.commands.clear()
    asyncio.run(update_scheduler.tick(in_window))
    assert not any("homeorch-update apply" in c for c in fake.commands)
    # The apply above recorded its check with the real clock, so place that check a day before
    # the next tick; otherwise this test only passes while today is earlier than the dates used here.
    later = datetime(2026, 10, 27, 3, 10, tzinfo=timezone.utc)

    async def age_last_check():
        state = await db.get_update_state(node["id"])
        state.last_check = (later - timedelta(days=1)).isoformat(timespec="seconds")
        await db.save_update_state(state)

    asyncio.run(age_last_check())
    asyncio.run(update_scheduler.tick(later))
    assert any("apt list --upgradable" in c for c in fake.commands)
    assert not any("homeorch-update apply" in c for c in fake.commands)


def test_failed_apply_notifies_home_assistant(client, fake_executor, monkeypatch):
    import httpx

    from app.services import homeassistant as ha

    calls = []

    def handler(request):
        calls.append((request.url.path, json.loads(request.content)))
        return httpx.Response(200, json=[])

    monkeypatch.setattr(ha, "transport", httpx.MockTransport(handler))
    client.put("/api/homeassistant/config", json={"url": "http://10.0.0.178", "token": "tok"})
    node = add_node(client)
    fake_executor([
        (r"PM=", CommandResult(0, probe_output(), "")),
        (r"pgrep", CommandResult(1, "", "")),
        (r"apt list --upgradable", CommandResult(0, APT_LIST, "")),
        (r"homeorch-update apply", CommandResult(100, "E: Sub-process /usr/bin/dpkg returned an error code (1)\n", "")),
    ])
    log = wait_run(client, client.post(f"/api/updates/nodes/{node['id']}/apply").json()["run_id"])
    assert "exited with code 100" in log
    path, body = calls[-1]
    assert path == "/api/services/persistent_notification/create"
    assert body["title"] == "Update failed on media box"

import asyncio
import json
import re
import shlex
from datetime import datetime, timezone

import pytest

from app import database as db
from app.models import BackupJob, BackupSchedule
from app.services import backup_scheduler, backup_service, restic
from app.services.executor import CommandResult

SNAPSHOT_ID = "a1b2c3d4" + "e5" * 28
SUMMARY = json.dumps({
    "message_type": "summary", "files_new": 3, "files_changed": 1, "files_unmodified": 40,
    "data_added": 2 * 1024 * 1024, "total_files_processed": 44, "total_bytes_processed": 50 * 1024 * 1024,
    "total_duration": 4.2, "snapshot_id": SNAPSHOT_ID,
})
SNAPSHOTS = json.dumps([{
    "time": "2026-10-27T02:00:05.1+00:00", "hostname": "{node}", "paths": ["/hostfs/srv/data", "/volumes/pgdata"],
    "tags": ["homeorch", "job:{job}"], "id": SNAPSHOT_ID, "short_id": SNAPSHOT_ID[:8],
    "summary": {"total_files_processed": 44, "total_bytes_processed": 52428800},
}])


def add_node(client, name="nas", hostname="10.0.0.30", **extra):
    body = {"name": name, "hostname": hostname, "ssh_user": "homelab", "os_type": "ubuntu", **extra}
    return client.post("/api/nodes", json=body).json()


def add_target(client, node_id, **extra):
    body = {"name": "NAS repo", "kind": "node", "node_id": node_id, "path": "/srv/restic", **extra}
    res = client.post("/api/backups/targets", json=body)
    assert res.status_code == 200, res.text
    return res.json()


def add_job(client, node_id, target_id, **extra):
    body = {"name": "App data", "node_id": node_id, "target_id": target_id,
            "sources": [{"kind": "path", "value": "/srv/data"}, {"kind": "volume", "value": "pgdata"}], **extra}
    res = client.post("/api/backups/jobs", json=body)
    assert res.status_code == 200, res.text
    return res.json()


def run_and_wait(client, path):
    res = client.post(path)
    assert res.status_code == 200, res.text
    run_id = res.json()["run_id"]
    log = client.get(f"/api/backups/runs/{run_id}/stream").text
    return client.get(f"/api/backups/runs/{run_id}").json(), log


def restic_rules(backup_exit=0, backup_out=SUMMARY + "\n", cat_config_exit=0):
    return [
        (r"docker version", CommandResult(0, "27.1.0\n", "")),
        (r" cat config --quiet", CommandResult(cat_config_exit, "", "")),
        (r" backup --json", CommandResult(backup_exit, backup_out, "")),
        (r"docker ps --format", CommandResult(0, "postgres\nnginx\n", "")),
    ]


def split(command):
    return shlex.split(command.removesuffix(" 2>&1"))


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------

def test_schedule_slots_and_overdue():
    sched = BackupSchedule(enabled=True, days=["mon", "thu"], time="02:30")
    now = datetime(2026, 10, 27, 12, 0, tzinfo=timezone.utc)  # a Tuesday
    assert backup_service.last_slot(sched, now) == datetime(2026, 10, 26, 2, 30, tzinfo=timezone.utc)
    assert backup_service.next_slot(sched, now) == datetime(2026, 10, 29, 2, 30, tzinfo=timezone.utc)
    assert backup_service.longest_gap(sched).days == 4  # thu -> mon
    assert backup_service.longest_gap(BackupSchedule(days=["sun"])).days == 7
    job = BackupJob(id="j", name="x", node_id="n", target_id="t", sources=[{"kind": "homeorch"}],
                    created_at="2026-10-20T00:00:00+00:00", updated_at="", schedule=sched)
    assert backup_service.is_overdue(job, now)
    job.last_success_at = "2026-10-26T02:31:00+00:00"
    assert not backup_service.is_overdue(job, now)
    job.schedule.enabled = False
    job.last_success_at = None
    assert not backup_service.is_overdue(job, now)


def test_paths_and_retention_args():
    from app.models import BackupRetention, Node
    node = Node(id="n", name="n", hostname="h", ssh_user="u", deploy_dir="/opt/homelab")
    assert restic.container_path("path", "./media", node) == "/hostfs/opt/homelab/media"
    assert restic.container_path("volume", "pgdata", node) == "/volumes/pgdata"
    assert restic.host_exclude("/srv/data/cache") == "/hostfs/srv/data/cache"
    assert restic.host_exclude("*.tmp") == "*.tmp"
    assert restic.strip_prefix("/hostfs/srv/data") == "/srv/data"
    assert restic.strip_prefix("/volumes/pgdata") == "volume pgdata"
    assert restic.restore_mounts(["/hostfs/srv/data", "/volumes/pgdata", "/homeorch"]) == [
        "/srv/data:/hostfs/srv/data", "pgdata:/volumes/pgdata"]
    assert restic.retention_args(BackupRetention(keep_last=2, keep_daily=7, keep_weekly=0, keep_monthly=0)) == [
        "--keep-last", "2", "--keep-daily", "7"]
    assert restic.retention_args(BackupRetention(keep_daily=0, keep_weekly=0, keep_monthly=0)) == []


def test_generated_ssh_key_is_openssh():
    key = restic.generate_ssh_key()
    assert key["private"].startswith("-----BEGIN OPENSSH PRIVATE KEY-----")
    assert key["public"].startswith("ssh-ed25519 ") and key["public"].endswith(" homeorch-backup")
    assert restic.authorized_keys_line(key["public"]).startswith("restrict ssh-ed25519 ")


def test_env_file_refuses_line_breaks():
    with pytest.raises(restic.BackupError):
        restic.env_file_content({"RESTIC_PASSWORD": "a\nb"})


# ---------------------------------------------------------------------------
# Targets and jobs
# ---------------------------------------------------------------------------

def test_target_password_is_generated_and_write_only(client):
    nas = add_node(client)
    target = add_target(client, nas["id"])
    assert target["password"] is None and target["has_password"] is True
    password = client.get(f"/api/backups/targets/{target['id']}/password").json()["password"]
    assert len(password) >= 24
    # Updating without a password keeps it.
    res = client.put(f"/api/backups/targets/{target['id']}",
                     json={"name": "Renamed", "kind": "node", "node_id": nas["id"], "path": "/srv/restic"})
    assert res.json()["name"] == "Renamed"
    assert client.get(f"/api/backups/targets/{target['id']}/password").json()["password"] == password


def test_target_validation(client):
    nas = add_node(client)
    res = client.post("/api/backups/targets", json={"name": "x", "kind": "node", "node_id": nas["id"]})
    assert res.status_code == 400
    res = client.post("/api/backups/targets", json={"name": "x", "kind": "s3", "node_id": nas["id"],
                                                     "url": "https://not-restic"})
    assert res.status_code == 422
    res = client.post("/api/backups/targets", json={"name": "x", "kind": "s3", "node_id": nas["id"],
                                                     "url": "s3:https://s3.example.com/bucket"})
    assert res.status_code == 400  # no keys
    res = client.post("/api/backups/targets", json={"name": "x", "kind": "s3", "node_id": nas["id"],
                                                     "url": "s3:https://s3.example.com/bucket",
                                                     "access_key_id": "AK", "secret_access_key": "SK"})
    assert res.status_code == 200 and res.json()["has_secret_access_key"] is True
    assert res.json()["secret_access_key"] is None


def test_job_validation(client):
    nas = add_node(client)
    target = add_target(client, nas["id"])
    body = {"name": "x", "node_id": nas["id"], "target_id": target["id"]}
    assert client.post("/api/backups/jobs", json={**body, "sources": []}).status_code == 422
    assert client.post("/api/backups/jobs", json={**body, "sources": [{"kind": "volume", "value": "a b"}]}
                       ).status_code == 422
    assert client.post("/api/backups/jobs", json={**body, "sources": [{"kind": "path", "value": "srv"}]}
                       ).status_code == 422
    assert client.post("/api/backups/jobs", json={**body, "sources": [{"kind": "homeorch"}, {"kind": "homeorch"}]}
                       ).status_code == 400
    # Other nodes can't reach a repository on the machine running HomeOrch.
    local_target = add_target(client, "node-local", path="/opt/homelab/restic")
    res = client.post("/api/backups/jobs", json={**body, "target_id": local_target["id"],
                                                 "sources": [{"kind": "homeorch"}]})
    assert res.status_code == 400 and "can't reach" in res.json()["detail"]
    # The target is in use, so it can't be deleted.
    add_job(client, nas["id"], target["id"])
    assert client.delete(f"/api/backups/targets/{target['id']}").status_code == 400


# ---------------------------------------------------------------------------
# Running backups
# ---------------------------------------------------------------------------

def test_backup_on_the_repository_node(client, fake_executor):
    fake = fake_executor(restic_rules())
    nas = add_node(client)
    target = add_target(client, nas["id"])
    job = add_job(client, nas["id"], target["id"], excludes=["/srv/data/cache", "*.tmp"],
                  stop_containers=["postgres", "redis"],
                  retention={"keep_last": 3, "keep_daily": 7, "keep_weekly": 0, "keep_monthly": 0})
    run, log = run_and_wait(client, f"/api/backups/jobs/{job['id']}/run")

    assert run["status"] == "success", log
    assert run["snapshot_id"] == SNAPSHOT_ID
    assert run["stats"]["files_new"] == 3 and run["stats"]["data_added"] == 2 * 1024 * 1024
    assert "Snapshot a1b2c3d4" in log

    env_file = "/opt/homelab/backups/.homeorch/" + target["id"] + ".env"
    env = fake.files[env_file]
    # Over SFTP even on its own node, so the repository has one owner.
    assert "RESTIC_REPOSITORY=sftp:homeorch@repo:/srv/restic\n" in env and "RESTIC_PASSWORD=" in env
    backup = next(c for c in fake.commands if " backup --json" in c)
    args = split(backup)
    assert "--env-file" in args and env_file in args
    assert not any(a.endswith(":/repo") for a in args)
    assert "/srv/data:/hostfs/srv/data:ro" in args and "pgdata:/volumes/pgdata:ro" in args
    assert args[args.index("--host") + 1] == nas["id"]
    assert f"job:{job['id']}" in args
    assert "/hostfs/srv/data/cache" in args and "*.tmp" in args
    assert args[-2:] == ["/hostfs/srv/data", "/volumes/pgdata"]
    # The password never appears on a command line.
    password = client.get(f"/api/backups/targets/{target['id']}/password").json()["password"]
    assert not any(password in c for c in fake.commands)
    # Only the running container listed in stop_containers is stopped, and started again after.
    stop_i = next(i for i, c in enumerate(fake.commands) if c.startswith("docker stop"))
    start_i = next(i for i, c in enumerate(fake.commands) if c.startswith("docker start"))
    backup_i = fake.commands.index(backup)
    assert stop_i < backup_i < start_i
    assert fake.commands[stop_i] == "docker stop -t 60 postgres"
    forget = split(next(c for c in fake.commands if " forget " in c))
    assert forget[forget.index("forget"):] == [
        "forget", "--host", nas["id"], "--tag", f"job:{job['id']}", "--group-by", "host,tags",
        "--keep-last", "3", "--keep-daily", "7", "--prune"]

    overview = client.get("/api/backups").json()
    view = overview["jobs"][0]
    assert view["last_status"] == "success" and view["last_snapshot_id"] == SNAPSHOT_ID
    assert overview["targets"][0]["initialized"] is True
    history = client.get(f"/api/backups/runs?job_id={job['id']}").json()
    assert [h["id"] for h in history] == [run["id"]] and history[0]["log"] == ""


def test_backup_to_another_node_over_sftp(client, fake_executor):
    fake = fake_executor(restic_rules())
    nas = add_node(client)
    app_box = add_node(client, name="apps", hostname="10.0.0.40", deploy_dir="/srv/homelab")
    target = add_target(client, nas["id"])
    job = add_job(client, app_box["id"], target["id"])
    run, log = run_and_wait(client, f"/api/backups/jobs/{job['id']}/run")
    assert run["status"] == "success", log

    key = asyncio.run(backup_service.ssh_key())
    assert any("authorized_keys" in c and f"restrict {key['public']}" in c for c in fake.commands)
    assert fake.files["/srv/homelab/backups/.homeorch/ssh/id_ed25519"] == key["private"]
    env = fake.files[f"/srv/homelab/backups/.homeorch/{target['id']}.env"]
    assert "RESTIC_REPOSITORY=sftp:homeorch@repo:/srv/restic\n" in env
    args = split(next(c for c in fake.commands if " backup --json" in c))
    sftp = args[args.index("-o") + 1]
    assert sftp.startswith("sftp.command=ssh -i /homeorch-ssh/id_ed25519")
    assert "homelab@10.0.0.30" in sftp and "-p 22" in sftp
    assert "/srv/homelab/backups/.homeorch/ssh:/homeorch-ssh" in args


def test_repository_on_the_homeorch_machine_is_mounted(client, fake_executor):
    fake = fake_executor(restic_rules())
    target = add_target(client, "node-local", path="/opt/homelab/restic")
    job = add_job(client, "node-local", target["id"])
    run, log = run_and_wait(client, f"/api/backups/jobs/{job['id']}/run")
    assert run["status"] == "success", log
    assert "RESTIC_REPOSITORY=/repo\n" in fake.files[f"/opt/homelab/backups/.homeorch/{target['id']}.env"]
    args = split(next(c for c in fake.commands if " backup --json" in c))
    assert "/opt/homelab/restic:/repo" in args and not any("sftp" in a for a in args)
    assert not any("authorized_keys" in c for c in fake.commands)


def test_new_repository_is_initialised(client, fake_executor):
    fake = fake_executor(restic_rules(cat_config_exit=10))
    nas = add_node(client)
    target = add_target(client, nas["id"])
    job = add_job(client, nas["id"], target["id"])
    run, log = run_and_wait(client, f"/api/backups/jobs/{job['id']}/run")
    assert run["status"] == "success", log
    assert any(re.search(r" init( 2>&1)?$", c) for c in fake.commands)


def test_wrong_password_fails_without_init(client, fake_executor):
    fake = fake_executor(restic_rules(cat_config_exit=12))
    nas = add_node(client)
    job = add_job(client, nas["id"], add_target(client, nas["id"])["id"])
    run, _ = run_and_wait(client, f"/api/backups/jobs/{job['id']}/run")
    assert run["status"] == "error" and "Can't open the repository" in run["summary"]
    assert not any(re.search(r" init( 2>&1)?$", c) for c in fake.commands)


def test_missing_volume_fails_before_backing_up(client, fake_executor):
    fake = fake_executor(restic_rules() + [(r"docker volume inspect", CommandResult(1, "", "no such volume"))])
    nas = add_node(client)
    job = add_job(client, nas["id"], add_target(client, nas["id"])["id"])
    run, _ = run_and_wait(client, f"/api/backups/jobs/{job['id']}/run")
    assert run["status"] == "error" and "pgdata doesn't exist" in run["summary"]
    assert not any(" backup --json" in c for c in fake.commands)
    assert client.get("/api/backups").json()["jobs"][0]["last_status"] == "error"


def test_unreadable_files_make_a_warning(client, fake_executor):
    error_line = json.dumps({"message_type": "error", "error": {"message": "permission denied"},
                             "during": "archival", "item": "/hostfs/srv/data/secret"})
    status_line = json.dumps({"message_type": "status", "percent_done": 0.5})
    fake_executor(restic_rules(backup_exit=3, backup_out=f"{status_line}\n{error_line}\n{SUMMARY}\n"))
    nas = add_node(client)
    job = add_job(client, nas["id"], add_target(client, nas["id"])["id"])
    run, log = run_and_wait(client, f"/api/backups/jobs/{job['id']}/run")
    assert run["status"] == "warning"
    assert "1 file(s) couldn't be read" in run["summary"]
    assert "permission denied" in log and "percent_done" not in log


def test_homeorch_database_is_staged_and_removed(client, fake_executor):
    fake = fake_executor(restic_rules())
    nas = add_node(client)
    job = add_job(client, nas["id"], add_target(client, nas["id"])["id"], sources=[{"kind": "homeorch"}])
    run, log = run_and_wait(client, f"/api/backups/jobs/{job['id']}/run")
    assert run["status"] == "success", log
    staged = "/opt/homelab/backups/.homeorch/staging/homelab.db"
    assert fake.files[staged].startswith(b"SQLite format 3")
    args = split(next(c for c in fake.commands if " backup --json" in c))
    assert "/opt/homelab/backups/.homeorch/staging:/homeorch:ro" in args and args[-1] == "/homeorch"
    assert any(c.startswith("rm -f") and staged in c for c in fake.commands)


def test_download_homeorch_database(client):
    res = client.get("/api/backups/homeorch.db")
    assert res.status_code == 200 and res.content.startswith(b"SQLite format 3")


# ---------------------------------------------------------------------------
# Snapshots and restore
# ---------------------------------------------------------------------------

def snapshot_rules(node_id, job_id):
    out = SNAPSHOTS.replace("{node}", node_id).replace("{job}", job_id)
    return restic_rules() + [(r" snapshots --json", CommandResult(0, out + "\n", ""))]


def test_snapshots_and_folder_restore(client, fake_executor):
    nas = add_node(client)
    target = add_target(client, nas["id"])
    job = add_job(client, nas["id"], target["id"])
    fake = fake_executor(snapshot_rules(nas["id"], job["id"]))
    snaps = client.get(f"/api/backups/targets/{target['id']}/snapshots").json()
    assert snaps[0]["node_id"] == nas["id"] and snaps[0]["job_id"] == job["id"] and snaps[0]["files"] == 44
    assert client.get("/api/backups").json()["targets"][0]["snapshot_count"] == 1

    res = client.post(f"/api/backups/targets/{target['id']}/restore",
                      json={"snapshot_id": SNAPSHOT_ID[:8], "include": "/hostfs/srv/data"})
    run_id = res.json()["run_id"]
    client.get(f"/api/backups/runs/{run_id}/stream")
    run = client.get(f"/api/backups/runs/{run_id}").json()
    assert run["status"] == "success", run["log"]
    args = split(next(c for c in fake.commands if " restore " in c))
    assert args[args.index("restore") + 1] == f"{SNAPSHOT_ID}:/hostfs/srv/data"
    mount = next(a for a in args if a.endswith(":/restore"))
    assert mount.startswith("/opt/homelab/backups/restore/a1b2c3d4-")
    assert not any(c.startswith("docker stop") for c in fake.commands)


def test_in_place_restore(client, fake_executor):
    nas = add_node(client)
    other = add_node(client, name="other", hostname="10.0.0.50")
    target = add_target(client, nas["id"])
    job = add_job(client, nas["id"], target["id"], stop_containers=["postgres"])
    fake = fake_executor(snapshot_rules(nas["id"], job["id"]))
    # Only on the node the snapshot came from.
    res = client.post(f"/api/backups/targets/{target['id']}/restore",
                      json={"snapshot_id": SNAPSHOT_ID, "mode": "in_place", "node_id": other["id"]})
    assert res.status_code == 400

    res = client.post(f"/api/backups/targets/{target['id']}/restore",
                      json={"snapshot_id": SNAPSHOT_ID, "mode": "in_place"})
    run_id = res.json()["run_id"]
    client.get(f"/api/backups/runs/{run_id}/stream")
    assert client.get(f"/api/backups/runs/{run_id}").json()["status"] == "success"
    restore = next(c for c in fake.commands if " restore " in c)
    args = split(restore)
    assert "/srv/data:/hostfs/srv/data" in args and "pgdata:/volumes/pgdata" in args
    assert args[args.index("--target") + 1] == "/" and "/homeorch" in args
    commands = fake.commands
    assert commands.index("docker stop -t 60 postgres") < commands.index(restore) < commands.index(
        "docker start postgres")


# ---------------------------------------------------------------------------
# Scheduler
# ---------------------------------------------------------------------------

def test_scheduler_runs_due_jobs_once(client, fake_executor):
    fake = fake_executor(restic_rules())
    nas = add_node(client)
    target = add_target(client, nas["id"])
    job = add_job(client, nas["id"], target["id"], schedule={"enabled": True, "days": ["tue"], "time": "02:00"})
    # A new job waits for its next scheduled time.
    stored = asyncio.run(db.get_backup("backup_jobs", job["id"]))
    assert stored.last_scheduled_at
    stored.last_scheduled_at = "2026-10-20T02:00:00+00:00"
    asyncio.run(db.save_backup("backup_jobs", stored))

    asyncio.run(backup_scheduler.tick(datetime(2026, 10, 27, 1, 0, tzinfo=timezone.utc)))
    assert not any(" backup --json" in c for c in fake.commands)
    asyncio.run(backup_scheduler.tick(datetime(2026, 10, 27, 2, 3, tzinfo=timezone.utc)))
    assert sum(" backup --json" in c for c in fake.commands) == 1
    asyncio.run(backup_scheduler.tick(datetime(2026, 10, 27, 2, 4, tzinfo=timezone.utc)))
    assert sum(" backup --json" in c for c in fake.commands) == 1
    stored = asyncio.run(db.get_backup("backup_jobs", job["id"]))
    assert stored.last_scheduled_at.startswith("2026-10-27T02:00")
    assert stored.last_status == "success"
    runs = asyncio.run(db.list_backup_runs(job_id=job["id"]))
    assert runs[0].trigger == "schedule"


def test_failed_restart_of_stopped_containers_fails_the_run(client, fake_executor):
    started = []

    def ps(_):  # postgres is running until the backup stops it, and doesn't come back
        return CommandResult(0, "nginx\n" if started else "postgres\nnginx\n", "")

    def start(_):
        started.append(True)
        return CommandResult(1, "", "Error: cannot start postgres")

    fake_executor([(r"^docker start", start), (r"docker ps --format", ps)] + restic_rules())
    nas = add_node(client)
    job = add_job(client, nas["id"], add_target(client, nas["id"])["id"], stop_containers=["postgres"])
    run, log = run_and_wait(client, f"/api/backups/jobs/{job['id']}/run")
    assert run["snapshot_id"] == SNAPSHOT_ID
    assert run["status"] == "error" and "Couldn't start postgres again" in run["summary"]
    assert client.get("/api/backups").json()["jobs"][0]["last_status"] == "error"


def test_cancel_removes_the_container_before_cleanup(fake_executor):
    import threading
    from app.models import Node
    fake = fake_executor([])
    node = Node(id="n", name="n", hostname="h", ssh_user="u")
    session = restic.Session(executor=fake, node=node, repo=restic.Repo(env={}), run_id="run1", env_file="/x.env")
    stop = threading.Event()
    stop.set()
    fake.stream = lambda command, stop=None: iter(())  # the SSH stream returns at once when stopped
    with pytest.raises(restic.Cancelled):
        list(restic._stream(session, "docker run ...", stop, []))
    assert fake.commands == ["docker ps -q --filter label=homeorch.backup=run1 | xargs -r docker rm -f"]

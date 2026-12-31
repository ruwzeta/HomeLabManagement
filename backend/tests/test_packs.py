"""Service packs: installing several catalog services together on one node."""
import re

import yaml


def _node(client, name="photos box", **kw):
    body = {"name": name, "hostname": "10.0.0.50", "cpu_cores": 8, "ram_gb": 32, **kw}
    return client.post("/api/nodes", json=body).json()


def _pack(client, pack_id="immich"):
    return next(p for p in client.get("/api/packs").json() if p["id"] == pack_id)


def _services(client, node_id):
    preview = client.get(f"/api/deploy/preview/{node_id}").json()
    return yaml.safe_load(preview["compose_yaml"])["services"], preview


def test_immich_pack_is_listed_and_available(client):
    pack = _pack(client)
    assert pack["state"] == "available" and pack["main"] == "immich-server"
    assert {m["service_id"] for m in pack["member_status"]} == {
        "immich-server", "immich-postgres", "immich-redis", "immich-machine-learning"}
    catalog = {s["id"]: s for s in client.get("/api/services").json()}
    assert catalog["immich-server"]["connector"]["health"]["path"] == "/api/server/ping"


def test_install_puts_every_member_on_one_node_and_renders_a_working_stack(client):
    node = _node(client, has_gpu=True, gpu_vendor="nvidia", gpu_count=1)
    res = client.post("/api/packs/immich/install", json={
        "node_id": node["id"],
        "inputs": {"library": "/mnt/photos/immich/", "database": "./immich/pg", "tz": "America/Toronto"},
    })
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["pack"]["state"] == "installed" and body["pack"]["node_id"] == node["id"]
    assert not any("GPU" in w for w in body["warnings"])

    services, preview = _services(client, node["id"])
    server = services["immich-server"]
    env = dict(e.split("=", 1) for e in server["environment"])
    assert env["DB_HOSTNAME"] == "immich-postgres" and env["REDIS_HOSTNAME"] == "immich-redis"
    assert env["IMMICH_MACHINE_LEARNING_URL"] == "http://immich-machine-learning:3003"
    assert env["DB_PASSWORD"] == "${SECRET_IMMICH_DB_PASSWORD}" and env["TZ"] == "America/Toronto"
    assert "/mnt/photos/immich:/data:rw" in server["volumes"]
    assert server["ports"] == ["2283:2283"]
    db = services["immich-postgres"]
    assert "./immich/pg:/var/lib/postgresql/data:rw" in db["volumes"] and "ports" not in db
    assert db["shm_size"] == "128mb"
    ml = services["immich-machine-learning"]
    assert ml["image"].endswith("-cuda") and "deploy" in ml
    # Every member gets the same time zone; the database password is letters and digits only.
    assert "TZ=America/Toronto" in ml["environment"]
    password = re.search(r"SECRET_IMMICH_DB_PASSWORD=(\S+)", preview["env_content"]).group(1).strip("'\"")
    assert re.fullmatch(r"[A-Za-z0-9]{32}", password)
    assert not [w for w in preview["warnings"] if "immich" in w.lower()]
    # The form opens again with what was chosen.
    assert _pack(client)["values"] == {"library": "/mnt/photos/immich", "database": "./immich/pg",
                                       "tz": "America/Toronto"}


def test_install_without_machine_learning_turns_it_off_in_immich(client):
    node = _node(client)
    body = client.post("/api/packs/immich/install", json={
        "node_id": node["id"], "skip": ["immich-machine-learning"]}).json()
    assert body["pack"]["state"] == "installed"
    services, preview = _services(client, node["id"])
    assert "immich-machine-learning" not in services
    env = dict(e.split("=", 1) for e in services["immich-server"]["environment"])
    assert env["IMMICH_MACHINE_LEARNING_ENABLED"] == "false"
    assert not [w for w in preview["warnings"] if "machine" in w.lower()]
    assert any("left out" in w for w in body["warnings"])

    # Installing again with it brings it back and clears the switch.
    client.post("/api/packs/immich/install", json={"node_id": node["id"]})
    services, _ = _services(client, node["id"])
    env = dict(e.split("=", 1) for e in services["immich-server"]["environment"])
    assert "immich-machine-learning" in services and "IMMICH_MACHINE_LEARNING_ENABLED" not in env


def test_cpu_node_gets_a_gpu_note(client):
    node = _node(client)
    body = client.post("/api/packs/immich/install", json={"node_id": node["id"]}).json()
    assert any("no GPU" in w for w in body["warnings"])


def test_install_rejects_bad_requests(client):
    node = _node(client)
    url = "/api/packs/immich/install"
    for bad in ("/mnt/a:/etc", "../etc", "/", "~/photos", "/mnt/$(rm)"):
        res = client.post(url, json={"node_id": node["id"], "inputs": {"library": bad}})
        assert res.status_code == 400, bad
    assert client.post(url, json={"node_id": node["id"], "skip": ["immich-postgres"]}).status_code == 400
    assert client.post(url, json={"node_id": node["id"], "inputs": {"nope": "x"}}).status_code == 400
    assert client.post(url, json={"node_id": node["id"], "inputs": {"tz": "a;b"}}).status_code == 400
    assert client.post(url, json={"node_id": "missing"}).status_code == 404
    assert client.post("/api/packs/nope/install", json={"node_id": node["id"]}).status_code == 404
    assert _pack(client)["state"] == "available"


def test_split_pack_is_flagged_and_remove_turns_members_off(client):
    a, b = _node(client, "a"), _node(client, "b")
    client.post("/api/packs/immich/install", json={"node_id": a["id"]})
    client.post("/api/services/allocations", json={"service_id": "immich-redis", "node_id": b["id"]})
    assert _pack(client)["state"] == "split"
    assert any("Immich pack" in w for w in client.get("/api/planner/validate").json()["warnings"])

    view = client.post("/api/packs/immich/remove").json()
    assert view["state"] == "available"
    allocs = {x["service_id"]: x for x in client.get("/api/services/allocations").json()}
    assert not allocs["immich-server"]["enabled"] and not allocs["immich-redis"]["enabled"]


def test_remove_keeps_what_a_kept_member_needs(client):
    node = _node(client)
    client.post("/api/packs/immich/install", json={"node_id": node["id"]})
    client.post("/api/services/custom", json={"id": "photo-sync", "name": "Photo sync", "category": "custom",
                                              "image": "alpine", "dependencies": ["immich-server"]})
    client.post("/api/services/allocations", json={"service_id": "photo-sync", "node_id": node["id"]})
    client.post("/api/packs/immich/remove")
    allocs = {x["service_id"]: x for x in client.get("/api/services/allocations").json()}
    for sid in ("immich-server", "immich-postgres", "immich-redis"):
        assert allocs[sid]["enabled"], sid
    assert not allocs["immich-machine-learning"]["enabled"]


def test_older_custom_service_under_a_pack_id_is_kept(client):
    import asyncio
    from app.database import connect
    from app.models import ServiceTemplate

    own = ServiceTemplate(id="immich-server", name="My Immich", category="custom", image="my/immich:1",
                          builtin=False)

    async def insert():
        async with connect() as db:
            await db.execute("INSERT INTO custom_services (id, data) VALUES (?, ?)", (own.id, own.model_dump_json()))
            await db.commit()
    asyncio.run(insert())

    catalog = [s for s in client.get("/api/services").json() if s["id"] == "immich-server"]
    assert len(catalog) == 1 and catalog[0]["image"] == "my/immich:1" and catalog[0]["builtin"] is False
    node = _node(client)
    assert client.post("/api/packs/immich/install", json={"node_id": node["id"]}).status_code == 409
    # It stays editable and deletable; once deleted, the pack's template is back.
    assert client.put("/api/services/custom/immich-server", json={**catalog[0], "image": "my/immich:2"}).status_code == 200
    assert client.delete("/api/services/custom/immich-server").status_code == 200
    back = next(s for s in client.get("/api/services").json() if s["id"] == "immich-server")
    assert back["builtin"] is True
    # A new custom service can't take a pack id.
    assert client.post("/api/services/custom", json={**catalog[0], "image": "x"}).status_code == 409
    assert client.delete("/api/services/custom/immich-server").status_code == 400

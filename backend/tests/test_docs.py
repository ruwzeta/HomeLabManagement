from datetime import date

from app.models import DocEntry
from app.services.docs import find_issues, mermaid_diagram


def _entry(id, name, **kw):
    return DocEntry(id=id, source="device", name=name, **kw)


def test_nodes_are_documented_from_what_homeorch_knows(demo_client):
    overview = demo_client.get("/api/docs").json()
    nodes = [e for e in overview["entries"] if e["source"] == "node"]
    assert len(nodes) == 4
    media = next(e for e in nodes if e["id"] == "node-ubuntu-1")
    # The SSH hostname is an address, so it stands in until an IP is typed in.
    assert media["ip"] == "192.168.1.101" and media["ip_source"] == "node"
    assert media["kind"] == "server"
    assert media["notes"] == "Primary storage array & hardware transcoding for Jellyfin."
    assert media["node"]["cpu_cores"] == 8
    assert "QuickSync" in media["node"]["gpu"]
    jellyfin = next(s for s in media["node"]["services"] if s["id"] == "jellyfin")
    assert "8096/tcp" in jellyfin["ports"]
    assert jellyfin["url"] == "http://192.168.1.101:8096"
    db_node = next(e for e in nodes if e["id"] == "node-ubuntu-2")
    postgres = next(s for s in db_node["node"]["services"] if s["id"] == "postgresql")
    assert postgres["url"] is None
    # Sorted by address.
    ips = [e["ip"] for e in overview["entries"] if e["ip"]]
    assert ips == sorted(ips, key=lambda ip: tuple(int(p) for p in ip.split(".")))


def test_devices_links_and_node_details(demo_client):
    router = demo_client.post("/api/docs/devices", json={
        "name": "Router", "kind": "router", "ip": "192.168.1.1", "ip_assignment": "static",
        "mac": "aa-bb-cc-dd-ee-ff", "manufacturer": "TP-Link", "model": "Archer AX55",
    })
    assert router.status_code == 200, router.text
    router = router.json()
    assert router["id"].startswith("dev-")
    assert router["mac"] == "AA:BB:CC:DD:EE:FF"

    saved = demo_client.put("/api/docs/nodes/node-ubuntu-1", json={
        "kind": "nas", "ip": "192.168.1.50", "ip_assignment": "reserved", "connected_to": router["id"],
        "port": "LAN 2", "location": "Closet rack", "serial": "SN123", "warranty_until": "2030-01-01",
        "notes": "## Disks\n- 4x 4TB",
    })
    assert saved.status_code == 200, saved.text

    entries = {e["id"]: e for e in demo_client.get("/api/docs").json()["entries"]}
    media = entries["node-ubuntu-1"]
    assert media["ip"] == "192.168.1.50" and media["ip_source"] == "docs"
    assert media["connected_to"] == router["id"] and media["kind"] == "nas"
    assert media["node"]["services"][0]["url"].startswith("http://192.168.1.50:")
    assert entries[router["id"]]["source"] == "device"

    # Removing the router clears the uplink that pointed at it.
    assert demo_client.delete(f"/api/docs/devices/{router['id']}").status_code == 200
    entries = {e["id"]: e for e in demo_client.get("/api/docs").json()["entries"]}
    assert entries["node-ubuntu-1"]["connected_to"] is None
    assert entries["node-ubuntu-1"]["location"] == "Closet rack"


def test_ipv6_is_canonical_and_bracketed_in_links(demo_client):
    demo_client.put("/api/docs/nodes/node-ubuntu-1", json={"ip": "2001:0DB8:0:0:0:0:0:1"})
    demo_client.post("/api/docs/devices", json={"name": "Other", "ip": "2001:db8::1"})
    overview = demo_client.get("/api/docs").json()
    media = next(e for e in overview["entries"] if e["id"] == "node-ubuntu-1")
    assert media["ip"] == "2001:db8::1"
    jellyfin = next(s for s in media["node"]["services"] if s["id"] == "jellyfin")
    assert jellyfin["url"] == "http://[2001:db8::1]:8096"
    assert [i["kind"] for i in overview["issues"]] == ["duplicate_ip"]


def test_validation(client):
    assert client.post("/api/docs/devices", json={"name": "x", "ip": "300.1.1.1"}).status_code == 422
    assert client.post("/api/docs/devices", json={"name": "x", "mac": "nope"}).status_code == 422
    assert client.post("/api/docs/devices", json={"name": "x", "purchase_date": "01/02/2024"}).status_code == 422
    assert client.post("/api/docs/devices", json={"name": "x", "warranty_until": "2026-02-30"}).status_code == 422
    assert client.post("/api/docs/devices", json={"name": ""}).status_code == 422
    assert client.post("/api/docs/devices", json={"name": "x", "connected_to": "dev-missing"}).status_code == 400
    assert client.put("/api/docs/nodes/node-local", json={"connected_to": "node-local"}).status_code == 400
    assert client.put("/api/docs/nodes/node-missing", json={}).status_code == 404
    assert client.put("/api/docs/devices/dev-missing", json={"name": "x"}).status_code == 404
    assert client.post("/api/docs/pages", json={"title": "x", "entry_ids": ["nope"]}).status_code == 400


def test_pages_and_node_delete_cleanup(demo_client):
    page = demo_client.post("/api/docs/pages", json={
        "title": "Rebuilding the media box", "body": "# Steps\n```bash\n# not a heading\napt update\n```",
        "entry_ids": ["node-ubuntu-1"], "tags": ["runbook", " runbook ", ""],
    }).json()
    assert page["tags"] == ["runbook"]
    updated = demo_client.put(f"/api/docs/pages/{page['id']}", json={**page, "title": "Media box rebuild"}).json()
    assert updated["title"] == "Media box rebuild" and updated["created_at"] == page["created_at"]
    assert [p["id"] for p in demo_client.get("/api/docs/pages").json()] == [page["id"]]

    demo_client.put("/api/docs/nodes/node-ubuntu-2", json={"connected_to": "node-ubuntu-1"})
    assert demo_client.delete("/api/nodes/node-ubuntu-1").status_code == 200
    assert demo_client.get("/api/docs/pages").json()[0]["entry_ids"] == []
    entries = {e["id"]: e for e in demo_client.get("/api/docs").json()["entries"]}
    assert entries["node-ubuntu-2"]["connected_to"] is None

    assert demo_client.delete(f"/api/docs/pages/{page['id']}").status_code == 200
    assert demo_client.delete(f"/api/docs/pages/{page['id']}").status_code == 404


def test_export_markdown(demo_client):
    router = demo_client.post("/api/docs/devices", json={"name": "Router | main", "kind": "router",
                                                         "ip": "192.168.1.1"}).json()
    demo_client.put("/api/docs/nodes/node-ubuntu-1", json={"connected_to": router["id"], "link": "wifi"})
    demo_client.post("/api/docs/pages", json={"title": "Media box", "entry_ids": ["node-ubuntu-1"],
                                              "body": "# Steps\n```bash\n# keep me\n```"})
    res = demo_client.get("/api/docs/export.md")
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("text/markdown")
    assert "attachment; filename=homelab-docs-" in res.headers["content-disposition"]
    md = res.text
    assert "## IP assignments" in md
    assert "| Router \\| main | 192.168.1.1 |" in md
    assert "```mermaid" in md and "-.-" in md
    assert "#### Steps" in md and "\n# keep me\n" in md
    assert "_About: Ubuntu Server 01" in md
    assert "Jellyfin: 8096/tcp" in md


def test_issues():
    a = _entry("a", "Router", ip="10.0.0.1")
    b = _entry("b", "Switch", ip="10.0.0.1", connected_to="c")
    c = _entry("c", "AP", connected_to="b")
    d = _entry("d", "Bulb", connected_to="gone", warranty_until="2026-01-01")
    e = _entry("e", "NAS", warranty_until="2026-11-10")
    f = _entry("f", "PC", warranty_until="2027-06-01")
    issues = find_issues([a, b, c, d, e, f], today=date(2026, 10, 26))
    kinds = sorted(i.kind for i in issues)
    assert kinds == ["duplicate_ip", "link_loop", "missing_link", "warranty", "warranty"]
    loop = next(i for i in issues if i.kind == "link_loop")
    assert set(loop.entry_ids) == {"b", "c"}


def test_mermaid_escapes_labels():
    diagram = mermaid_diagram([_entry("a", 'Say "hi"', ip="10.0.0.1"), _entry("b", "B", connected_to="a", port="p1")])
    assert "n0[\"Say 'hi'<br/>10.0.0.1\"]" in diagram
    assert "n0 ---|p1| n1" in diagram

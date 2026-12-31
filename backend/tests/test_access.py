import asyncio
import base64
import json
import re

import httpx
import pytest

from app.services import access, connectors, exposure
from app.services.executor import CommandResult

from tests.test_connectors import ps, ps_row


@pytest.fixture(autouse=True)
def clean_state(monkeypatch):
    for store in (connectors._state, connectors._since_ts, connectors._meta, connectors._keys):
        store.clear()
    monkeypatch.setattr(exposure, "_last", None)
    monkeypatch.setattr(exposure, "ssdp_discover", lambda: [])
    yield


def _place(client, node_id, *service_ids):
    for sid in service_ids:
        res = client.post("/api/services/allocations", json={"service_id": sid, "node_id": node_id})
        assert res.status_code == 200, res.text


@pytest.fixture
def lab(client):
    nas = client.post("/api/nodes", json={"name": "NAS", "hostname": "10.0.0.5"}).json()
    edge = client.post("/api/nodes", json={"name": "Edge", "hostname": "10.0.0.2"}).json()
    _place(client, nas["id"], "jellyfin", "searxng", "ollama", "postgresql")
    _place(client, edge["id"], "caddy")
    return {"nas": nas, "edge": edge}


def test_every_web_service_gets_a_home_name(client, lab):
    v = client.get("/api/access").json()
    routes = {r["service_id"]: r for r in v["routes"]}
    assert set(routes) == {"jellyfin", "searxng"}  # ollama and postgresql have no web UI; nor is Caddy routed to itself
    jf = routes["jellyfin"]
    assert jf["name"] == "jellyfin.home.arpa" and jf["url"] == "https://jellyfin.home.arpa"
    assert jf["upstream"] == "10.0.0.5:8096" and jf["node_name"] == "NAS"
    assert routes["searxng"]["note"].startswith("No login")
    assert "local_certs" in v["caddyfile"]
    assert "jellyfin.home.arpa {\n\treverse_proxy 10.0.0.5:8096\n}" in v["caddyfile"]
    assert v["hosts_file"].splitlines() == ["10.0.0.2\tjellyfin.home.arpa", "10.0.0.2\tsearxng.home.arpa"]
    assert v["proxy"]["node_name"] == "Edge" and v["proxy"]["host"] == "10.0.0.2"
    assert v["dns"] is None and v["warnings"] == []


def test_names_domain_and_hidden_services(client, lab):
    res = client.put("/api/access/config", json={
        "domain": "lab.example.com", "tls": "off", "names": {"jellyfin": "Movies"}, "hidden": ["searxng"],
        "homeorch_upstream": "10.0.0.93:8000"})
    assert res.status_code == 200, res.text
    v = client.get("/api/access").json()
    routes = {r["service_id"]: r for r in v["routes"]}
    assert routes["jellyfin"]["url"] == "http://movies.lab.example.com"
    assert routes["homeorch"]["upstream"] == "10.0.0.93:8000"
    assert routes["searxng"]["enabled"] is False and "searxng" not in v["caddyfile"]
    assert "auto_https off" in v["caddyfile"] and "http://movies.lab.example.com {" in v["caddyfile"]
    assert any("HOMEORCH_ALLOWED_HOSTS" in w for w in v["warnings"])


def test_bad_and_clashing_names_are_refused(client, lab):
    assert client.put("/api/access/config", json={"names": {"jellyfin": "my movies"}}).status_code == 400
    clash = client.put("/api/access/config", json={"names": {"searxng": "jellyfin"}})
    assert clash.status_code == 400 and "would both be" in clash.json()["detail"]
    assert client.put("/api/access/config", json={"domain": "-bad-"}).status_code == 422
    assert client.put("/api/access/config", json={"homeorch_upstream": "x y"}).status_code == 422


def test_adguard_on_caddys_machine_warns_about_port_80(client, lab):
    _place(client, lab["edge"]["id"], "adguardhome")
    v = client.get("/api/access").json()
    assert any("port 80" in w for w in v["warnings"])
    assert v["dns"]["answer"] == "10.0.0.2"


def test_apply_validates_inside_caddy_then_reloads(client, lab, fake_executor):
    fake = fake_executor()
    res = client.post("/api/access/apply")
    assert res.status_code == 200 and res.json()["message"] == "Caddy on Edge now serves 2 names."
    cmd = fake.commands[-1]
    assert cmd.startswith("docker exec caddy sh -c ")
    blob = re.search(r"echo (\S+) \| base64 -d", cmd).group(1)
    assert base64.b64decode(blob).decode() == client.get("/api/access").json()["caddyfile"]
    assert cmd.index("caddy validate") < cmd.index("mv /etc/caddy/Caddyfile.new") < cmd.index("caddy reload")


def test_apply_reports_a_rejected_file_and_a_missing_container(client, lab, fake_executor):
    fake_executor([(r"^docker exec", CommandResult(1, "", "Error: adapting config: unrecognized directive"))])
    res = client.post("/api/access/apply")
    assert res.status_code == 400 and "kept its old settings" in res.json()["detail"]
    fake_executor([(r"^docker exec", CommandResult(1, "", "Error response from daemon: No such container: caddy"))])
    assert "isn't running on Edge" in client.post("/api/access/apply").json()["detail"]


def test_apply_needs_caddy(client):
    node = client.post("/api/nodes", json={"name": "NAS", "hostname": "10.0.0.5"}).json()
    _place(client, node["id"], "jellyfin")
    assert any("Caddy isn't placed" in w for w in client.get("/api/access").json()["warnings"])
    assert client.post("/api/access/apply").status_code == 400


def test_root_certificate_download(client, lab, fake_executor):
    pem = "-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----\n"
    fake_executor([(r"cat /data/caddy/pki/authorities/local/root.crt", CommandResult(0, pem, ""))])
    res = client.get("/api/access/root-certificate")
    assert res.status_code == 200 and res.text == pem and "attachment" in res.headers["content-disposition"]
    fake_executor([(r"cat /data", CommandResult(1, "", "No such file"))])
    assert client.get("/api/access/root-certificate").status_code == 400


@pytest.fixture
def adguard(client, lab, monkeypatch):
    """AdGuard Home on the NAS with a rewrite list. Returns (records, calls)."""
    _place(client, lab["nas"]["id"], "adguardhome")
    client.put("/api/connectors/adguardhome/credential", json={"value": "admin:pw"})
    records = [{"domain": "router.home.arpa", "answer": "10.0.0.1"},
               {"domain": "searxng.home.arpa", "answer": "10.0.0.9"}]
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host != "10.0.0.5" or (request.url.port or 80) != 80:
            return httpx.Response(404)
        if request.headers.get("authorization") != "Basic " + base64.b64encode(b"admin:pw").decode():
            return httpx.Response(401)
        if request.url.path == "/control/rewrite/list":
            return httpx.Response(200, json=records)
        body = json.loads(request.content)
        calls.append((request.url.path.rsplit("/", 1)[-1], body["domain"], body["answer"]))
        if request.url.path.endswith("/add"):
            records.append(body)
        elif request.url.path.endswith("/delete"):
            records.remove(body)
        return httpx.Response(200, text="OK")

    monkeypatch.setattr(connectors, "transport", httpx.MockTransport(handler))
    return records, calls


def test_dns_adds_missing_names_and_leaves_other_records_alone(client, adguard):
    records, calls = adguard
    plan = client.get("/api/access/dns").json()
    actions = {(c["action"], c["domain"]) for c in plan["changes"]}
    # searxng.home.arpa already exists with someone else's answer: kept, never overwritten.
    assert ("add", "jellyfin.home.arpa") in actions and ("conflict", "searxng.home.arpa") in actions
    assert plan["other_records"] == 2 and calls == []

    done = client.post("/api/access/dns/apply").json()
    assert done["applied"] and calls == [("add", "jellyfin.home.arpa", "10.0.0.2"), ("add", "adguard.home.arpa", "10.0.0.2")]
    assert asyncio.run(access.get_config()).managed_records == [["adguard.home.arpa", "10.0.0.2"], ["jellyfin.home.arpa", "10.0.0.2"]]
    assert client.post("/api/access/dns/apply").json()["message"] == "DNS records are already up to date."


def test_dns_changes_and_removes_only_its_own_records(client, adguard):
    records, calls = adguard
    client.post("/api/access/dns/apply")
    client.put("/api/access/config", json={"names": {"jellyfin": "movies"}})
    calls.clear()
    client.post("/api/access/dns/apply")
    assert calls == [("add", "movies.home.arpa", "10.0.0.2"), ("delete", "jellyfin.home.arpa", "10.0.0.2")]
    assert {"domain": "router.home.arpa", "answer": "10.0.0.1"} in records
    assert asyncio.run(access.get_config()).managed_records == [["adguard.home.arpa", "10.0.0.2"], ["movies.home.arpa", "10.0.0.2"]]


def test_dns_needs_adguard(client, lab):
    res = client.get("/api/access/dns")
    assert res.status_code == 400 and "hosts-file" in res.json()["detail"]


# ---------------------------------------------------------------------------
# Exposure audit
# ---------------------------------------------------------------------------

def test_parse_docker_ports_and_ss():
    assert exposure.parse_docker_ports(
        "0.0.0.0:8096->8096/tcp, [::]:8096->8096/tcp, 127.0.0.1:5432->5432/tcp, 53/udp, 0.0.0.0:53->53/udp"
    ) == [("0.0.0.0", 8096, 8096, "tcp"), ("127.0.0.1", 5432, 5432, "tcp"), ("0.0.0.0", 53, 53, "udp")]
    ss = ("LISTEN 0 4096 0.0.0.0:22 0.0.0.0:*\nLISTEN 0 4096 [::]:22 [::]:*\n"
          "LISTEN 0 128 127.0.0.53%lo:53 0.0.0.0:*\nLISTEN 0 4096 *:2375 *:*\n")
    assert exposure.parse_ss(ss) == [("0.0.0.0", 22), ("127.0.0.53", 53), ("0.0.0.0", 2375)]


def _docker_and_ss(command):
    if command.startswith("docker ps"):
        return ps(ps_row("jellyfin", ports="0.0.0.0:8096->8096/tcp, [::]:8096->8096/tcp"),
                  ps_row("ollama", ports="0.0.0.0:11434->11434/tcp"),
                  ps_row("postgresql", ports="127.0.0.1:5432->5432/tcp"),
                  ps_row("grafana", ports="0.0.0.0:3000->3000/tcp"))
    if command.startswith("ss "):
        return CommandResult(0, "LISTEN 0 4096 0.0.0.0:22 0.0.0.0:*\nLISTEN 0 4096 *:2375 *:*\n"
                                "LISTEN 0 4096 0.0.0.0:8096 0.0.0.0:*\n", "")
    return CommandResult(0, "", "")


def test_audit_ranks_what_needs_fixing(client, lab, fake_executor):
    fake_executor([(r".", _docker_and_ss)])
    assert client.post("/api/access/apply").status_code == 200
    report = client.post("/api/access/exposure?router_check=false").json()
    first = report["findings"][0]
    assert first["severity"] == "critical" and first["title"].startswith("Docker API without TLS")
    nas_findings = [f for f in report["findings"] if f["node_name"] == "NAS"]
    by_service = {f["service_id"]: f for f in nas_findings if f["service_id"]}
    assert by_service["ollama"]["severity"] == "medium" and "no login" in by_service["ollama"]["title"]
    assert "postgresql" not in by_service  # bound to 127.0.0.1 only
    # Caddy serves Jellyfin over HTTPS since the Apply, so it isn't flagged for plain HTTP.
    assert "jellyfin" not in by_service
    assert any(f["title"] == "grafana isn't managed by HomeOrch" for f in nas_findings)
    ports = [(p["node_name"], p["port"], p["source"]) for p in report["ports"]]
    assert ("NAS", 8096, "container") in ports and ("NAS", 8096, "host") not in ports  # docker-proxy isn't doubled
    assert report["router"]["checked"] is False
    assert client.get("/api/access/exposure").json()["checked_at"] == report["checked_at"]


def test_audit_flags_plain_http_logins_without_caddy(client, fake_executor):
    node = client.post("/api/nodes", json={"name": "NAS", "hostname": "10.0.0.5"}).json()
    _place(client, node["id"], "jellyfin")
    fake_executor([(r"^docker ps", ps(ps_row("jellyfin", ports="0.0.0.0:8096->8096/tcp")))])
    report = client.post("/api/access/exposure?router_check=false").json()
    jf = next(f for f in report["findings"] if f["service_id"] == "jellyfin")
    assert jf["severity"] == "low" and "plain HTTP" in jf["title"]


IGD_XML = """<?xml version="1.0"?>
<root xmlns="urn:schemas-upnp-org:device-1-0"><device><deviceList><device><deviceList><device>
<serviceList><service><serviceType>urn:schemas-upnp-org:service:WANIPConnection:1</serviceType>
<controlURL>/ctl/IPConn</controlURL></service></serviceList></device></deviceList></device></deviceList></device></root>"""


def test_audit_reads_router_forwards(client, lab, fake_executor, monkeypatch):
    fake_executor([(r".", _docker_and_ss)])
    monkeypatch.setattr(exposure, "ssdp_discover", lambda: ["http://10.0.0.1:5000/rootDesc.xml", "http://8.8.8.8/x.xml"])
    entries = [("11434", "10.0.0.5", "ollama"), ("443", "10.0.0.2", "caddy")]

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "10.0.0.1"  # the public address is never fetched
        if request.method == "GET":
            return httpx.Response(200, text=IGD_XML)
        index = int(re.search(rb"<NewPortMappingIndex>(\d+)<", request.content).group(1))
        if index >= len(entries):
            return httpx.Response(500, text="<errorCode>713</errorCode>")
        port, client_ip, desc = entries[index]
        return httpx.Response(200, text=f"<NewExternalPort>{port}</NewExternalPort><NewProtocol>TCP</NewProtocol>"
                                        f"<NewInternalPort>{port}</NewInternalPort><NewInternalClient>{client_ip}"
                                        f"</NewInternalClient><NewPortMappingDescription>{desc}</NewPortMappingDescription>")

    monkeypatch.setattr(exposure, "transport", httpx.MockTransport(handler))
    report = client.post("/api/access/exposure").json()
    assert report["router"]["reachable"] and report["router"]["forwards"] == 2
    router = [f for f in report["findings"] if f["bind"] == "internet" and f["port"]]
    ollama = next(f for f in router if f["port"] == 11434)
    assert ollama["severity"] == "critical" and ollama["service_id"] == "ollama"
    assert next(f for f in router if f["port"] == 443)["severity"] == "high"
    assert any(f["title"] == "UPnP is on at the router" for f in report["findings"])


def test_audit_without_a_router_says_so(client, lab, fake_executor):
    fake_executor([(r".", _docker_and_ss)])
    report = client.post("/api/access/exposure").json()
    assert report["router"]["reachable"] is False and "UPnP" in report["router"]["detail"]


def test_https_counts_only_after_an_apply_with_https_on(client, lab, fake_executor):
    fake_executor([(r".", _docker_and_ss)])
    def jellyfin_flagged():
        report = client.post("/api/access/exposure?router_check=false").json()
        return any(f["service_id"] == "jellyfin" and "plain HTTP" in f["title"] for f in report["findings"])
    assert jellyfin_flagged()  # Caddy placed but never applied
    client.post("/api/access/apply")
    assert not jellyfin_flagged()
    client.put("/api/access/config", json={"tls": "off"})
    client.post("/api/access/apply")
    assert jellyfin_flagged()


def test_dns_keeps_ownership_of_records_added_before_a_failure(client, adguard, monkeypatch):
    records, calls = adguard
    real = connectors._api

    async def flaky(t, method, path, body=None, timeout=connectors.API_TIMEOUT):
        if path.endswith("/add") and body["domain"].startswith("adguard."):
            raise connectors.ConnectorError("AdGuard Home answered 500")
        return await real(t, method, path, body, timeout)

    monkeypatch.setattr(connectors, "_api", flaky)
    assert client.post("/api/access/dns/apply").status_code == 502
    assert asyncio.run(access.get_config()).managed_records == [["jellyfin.home.arpa", "10.0.0.2"]]


def test_dns_never_removes_an_answer_someone_added_to_its_name(client, adguard):
    records, calls = adguard
    client.post("/api/access/dns/apply")
    records.append({"domain": "jellyfin.home.arpa", "answer": "fd00::5"})  # added by hand in AdGuard Home
    client.put("/api/access/config", json={"hidden": ["jellyfin"]})
    calls.clear()
    plan = client.post("/api/access/dns/apply").json()
    assert calls == [("delete", "jellyfin.home.arpa", "10.0.0.2")]
    assert {"domain": "jellyfin.home.arpa", "answer": "fd00::5"} in records
    assert plan["other_records"] >= 1


def test_route_links_keep_the_web_path(client, lab):
    _place(client, lab["nas"]["id"], "qdrant")
    routes = {r["service_id"]: r for r in client.get("/api/access").json()["routes"]}
    assert routes["qdrant"]["url"] == "https://qdrant.home.arpa/dashboard"
    assert routes["qdrant"]["upstream"] == "10.0.0.5:6333"


def test_local_node_in_a_container_is_reported_as_partly_checked(client, lab, fake_executor):
    fake_executor([(r"/.dockerenv", CommandResult(0, exposure.IN_CONTAINER + "\n", "")), (r".", _docker_and_ss)])
    report = client.post("/api/access/exposure?router_check=false").json()
    local = [f for f in report["findings"] if f["title"].startswith("Couldn't list what else listens on")]
    assert len(local) == 1 and "SSH node" in local[0]["fix"]


def test_ports_published_on_a_gateway_belong_to_the_routed_service(client, fake_executor):
    node = client.post("/api/nodes", json={"name": "NAS", "hostname": "10.0.0.5"}).json()
    _place(client, node["id"], "gluetun", "bazarr")
    fake_executor([(r"^docker ps", ps(ps_row("gluetun", ports="0.0.0.0:6767->6767/tcp"), ps_row("bazarr")))])
    report = client.post("/api/access/exposure?router_check=false").json()
    port = next(p for p in report["ports"] if p["port"] == 6767)
    assert port["service_id"] == "bazarr" and port["login"] == "optional"
    assert any(f["service_id"] == "bazarr" and "login turned off" in f["title"] for f in report["findings"])


def test_a_loopback_or_udp_publication_doesnt_hide_a_host_listener(client, fake_executor):
    node = client.post("/api/nodes", json={"name": "NAS", "hostname": "10.0.0.5"}).json()

    def answer(command):
        if command.startswith("docker ps"):
            return ps(ps_row("x", ports="127.0.0.1:2375->2375/tcp"), ps_row("y", ports="0.0.0.0:445->445/udp"))
        if command.startswith("ss "):
            return CommandResult(0, "LISTEN 0 4096 10.0.0.5:2375 0.0.0.0:*\nLISTEN 0 50 0.0.0.0:445 0.0.0.0:*\n", "")
        return CommandResult(0, "", "")

    fake_executor([(r".", answer)])
    report = client.post("/api/access/exposure?router_check=false").json()
    titles = [f["title"] for f in report["findings"] if f["node_name"] == "NAS"]
    assert "Docker API without TLS is open on NAS" in titles
    assert "Windows file sharing (SMB) is open on NAS" in titles

import os

import pytest

from app.config import settings
from app.models import ServiceTemplate
from app.security import is_trusted_host, origin_allowed


@pytest.mark.parametrize("host", ["192.168.1.10:8000", "[::1]:8000", "localhost:8000", "donnas-pc:8000",
                                  "homeorch.lan", "nas.local", "pi.home.arpa", "testserver"])
def test_home_network_hosts_are_trusted(host):
    assert is_trusted_host(host)


@pytest.mark.parametrize("host", ["evil.example.com", "rebind.attacker.net:8000", ""])
def test_public_names_are_not_trusted_unless_listed(host):
    assert not is_trusted_host(host)
    if host:
        assert is_trusted_host(host, [host.split(":")[0]])


def test_origin_rules():
    assert origin_allowed("http://192.168.1.10:8000", "192.168.1.10:8000", [])
    assert origin_allowed("http://localhost:5173", "127.0.0.1:8000", [])  # Vite dev server
    assert origin_allowed("https://ha.example.com", "192.168.1.10:8000", ["https://ha.example.com"])
    assert not origin_allowed("https://evil.example.com", "192.168.1.10:8000", [])
    assert not origin_allowed("null", "192.168.1.10:8000", [])
    assert origin_allowed("https://evil.example.com", "192.168.1.10:8000", ["*"])


def test_cross_site_requests_are_refused(client):
    res = client.post("/api/nodes/node-local/test", headers={"Origin": "https://evil.example.com"})
    assert res.status_code == 403 and "Cross-site" in res.json()["detail"]
    # An <img> or link on another site sends no Origin, only fetch metadata; some GETs start deploys.
    res = client.get("/api/deploy/stop/node-local/stream", headers={"Sec-Fetch-Site": "cross-site"})
    assert res.status_code == 403
    assert client.get("/api/nodes", headers={"Sec-Fetch-Site": "none"}).status_code == 200
    # Same-origin requests from the UI still work.
    assert client.get("/api/nodes", headers={"Origin": "http://testserver"}).status_code == 200


def test_rebinding_hostnames_are_refused_without_a_token(client, monkeypatch):
    assert client.get("/api/nodes", headers={"Host": "rebind.attacker.net"}).status_code == 403
    monkeypatch.setattr(settings, "allowed_hosts", ["homeorch.example.com"])
    assert client.get("/api/nodes", headers={"Host": "homeorch.example.com"}).status_code == 200
    # With a token the attacker's origin can't authenticate, so any hostname is fine.
    monkeypatch.setattr(settings, "api_token", "s3cret")
    res = client.get("/api/nodes", headers={"Host": "homeorch.tail1234.ts.net", "Authorization": "Bearer s3cret"})
    assert res.status_code == 200


def test_query_string_token_only_works_for_downloads(client, monkeypatch):
    monkeypatch.setattr(settings, "api_token", "s3cret")
    assert client.get("/api/nodes?token=s3cret").status_code == 200
    assert client.post("/api/nodes/node-local/test?token=s3cret").status_code == 401


def test_service_docs_links_must_be_web_urls():
    base = {"id": "x", "name": "x", "image": "x", "category": "custom"}
    assert ServiceTemplate(**base, docs_url="javascript:alert(1)").docs_url is None
    assert ServiceTemplate(**base, docs_url="https://docs.example.com").docs_url == "https://docs.example.com"


def test_loopback_dev_frontend_passes_cors(client):
    res = client.options("/api/nodes", headers={"Origin": "http://localhost:5173", "Access-Control-Request-Method": "GET",
                                                "Access-Control-Request-Headers": "authorization"})
    assert res.status_code == 200 and res.headers["access-control-allow-origin"] == "http://localhost:5173"
    res = client.options("/api/nodes", headers={"Origin": "https://evil.example.com", "Access-Control-Request-Method": "GET"})
    assert "access-control-allow-origin" not in res.headers


def test_api_token_is_generated_once_and_kept(tmp_path, monkeypatch):
    from app import config
    monkeypatch.setattr(config, "API_TOKEN_FILE", tmp_path / "api_token")
    monkeypatch.delenv("HOMEORCH_API_TOKEN", raising=False)
    token, new = config._load_api_token()
    assert new and len(token) == 64
    assert (tmp_path / "api_token").stat().st_mode & 0o777 == 0o600
    assert config._load_api_token() == (token, False)
    monkeypatch.setenv("HOMEORCH_API_TOKEN", "from-env")
    assert config._load_api_token() == ("from-env", False)


def test_concurrent_first_starts_agree_on_one_token(tmp_path, monkeypatch):
    from app import config
    monkeypatch.setattr(config, "API_TOKEN_FILE", tmp_path / "api_token")
    monkeypatch.delenv("HOMEORCH_API_TOKEN", raising=False)
    real_open = os.open

    def racing_open(path, flags, mode=0o777):  # another worker creates the file just before us
        (tmp_path / "api_token").write_text("winner\n")
        return real_open(path, flags, mode)

    monkeypatch.setattr(config.os, "open", racing_open)
    assert config._load_api_token() == ("winner", False)

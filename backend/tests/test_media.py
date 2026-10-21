import json

import httpx
import pytest

from app.services import executor as ex
from app.services import media

JF_USERS = [
    {"Id": "a" * 32, "Name": "admin", "Policy": {"IsAdministrator": True, "IsDisabled": False,
                                                "AuthenticationProviderId": "Default"}},
    {"Id": "b" * 32, "Name": "kid", "Policy": {"IsAdministrator": False, "IsDisabled": False,
                                              "AuthenticationProviderId": "Default"}},
]
SESSIONS = [
    {"Id": "s1", "UserName": "kid", "Client": "Android TV", "DeviceName": "Shield",
     "NowPlayingItem": {"Name": "Pilot", "SeriesName": "Bluey", "RunTimeTicks": 4_000},
     "PlayState": {"PositionTicks": 1_000, "PlayMethod": "Transcode"},
     "TranscodingInfo": {"HardwareAccelerationType": "qsv", "TranscodeReasons": ["AudioCodecNotSupported"]}},
    {"Id": "s2", "UserName": "admin", "Client": "Web"},  # idle: not listed
]
CONFIG_XML = "<Config>\n  <Port>7878</Port>\n  <ApiKey>0123456789abcdef0123456789abcdef</ApiKey>\n</Config>\n"


@pytest.fixture
def servers(monkeypatch):
    """Fake Jellyfin (:8096), Jellyseerr (:5055), Radarr (:7878) and Sonarr (:8989).
    Returns the requests they received and a mutable 'mode'."""
    class Seen(list):
        mode = {"jf_auth": True, "seerr_configured": False, "radarr_folders": [], "sonarr_existing": True,
                "seerr_2_7": False}

    seen = Seen()

    def jellyfin(request: httpx.Request, path: str) -> httpx.Response:
        if not seen.mode["jf_auth"]:
            return httpx.Response(401)
        if path == "/System/Info":
            return httpx.Response(200, json={"ServerName": "nas", "Version": "10.11.2", "HasPendingRestart": False})
        if path == "/Items/Counts":
            return httpx.Response(200, json={"MovieCount": 12, "SeriesCount": 3, "EpisodeCount": 40})
        if path == "/Library/VirtualFolders":
            return httpx.Response(200, json=[{"Name": "Movies", "ItemId": "f" * 32, "CollectionType": "movies",
                                              "Locations": ["/data/movies"], "RefreshStatus": "Idle"}])
        if path == "/Sessions":
            return httpx.Response(200, json=SESSIONS)
        if path == "/Users":
            return httpx.Response(200, json=JF_USERS)
        if path.startswith("/Users/") and request.method == "GET":
            return httpx.Response(200, json=next(u for u in JF_USERS if u["Id"] == path.split("/")[2]))
        if path == "/System/Configuration/encoding" and request.method == "GET":
            return httpx.Response(200, json={"HardwareAccelerationType": "none", "EncoderPreset": "fast"})
        if request.method == "POST":
            return httpx.Response(204)
        return httpx.Response(404)

    def jellyseerr(request: httpx.Request, path: str) -> httpx.Response:
        keyed = request.headers.get("x-api-key") == "seerrkey"
        cookie = "connect.sid=abc" in request.headers.get("cookie", "")
        if path == "/api/v1/settings/public":
            return httpx.Response(200, json={"initialized": seen.mode["seerr_configured"],
                                             "mediaServerType": 2 if seen.mode["seerr_configured"] else 4})
        if path == "/api/v1/status":
            return httpx.Response(200, json={"version": "2.7.3", "updateAvailable": False})
        if path == "/api/v1/auth/jellyfin":
            body = json.loads(request.content)
            if body["password"] != "pw":
                return httpx.Response(401, json={"message": "Unauthorized"})
            seen.mode["seerr_configured"] = True
            return httpx.Response(200, json={"id": 1}, headers={"set-cookie": "connect.sid=abc; Path=/; HttpOnly"})
        if not (keyed or cookie):
            return httpx.Response(403, json={"message": "You do not have permission"})
        if path == "/api/v1/settings/main":
            return httpx.Response(200, json={"apiKey": "seerrkey"})
        if path == "/api/v1/request/count":
            return httpx.Response(200, json={"pending": 1, "approved": 4, "total": 5})
        if path == "/api/v1/request":
            return httpx.Response(200, json={"pageInfo": {}, "results": [
                {"id": 7, "type": "movie", "status": 1, "media": {"tmdbId": 603},
                 "requestedBy": {"displayName": "kid"}, "createdAt": "2026-10-20T10:00:00.000Z"},
                {"id": 8, "type": "tv", "status": 1, "media": {"tmdbId": 999}, "seasons": [{"seasonNumber": 1}]},
            ]})
        if path == "/api/v1/movie/603":
            return httpx.Response(200, json={"title": "The Matrix", "releaseDate": "1999-03-31", "posterPath": "/m.jpg"})
        if path == "/api/v1/user":
            return httpx.Response(200, json={"results": [{"id": 1, "jellyfinUserId": "a" * 32}]})
        if path == "/api/v1/user/import-from-jellyfin":
            return httpx.Response(201, json=[{"id": 2}])
        library = [{"id": "f" * 32, "name": "Movies", "enabled": False}]
        if path == "/api/v1/settings/jellyfin/library/sync":
            # Jellyseerr 2.7 has no sync route: it syncs through GET ...library?sync=true.
            return httpx.Response(404) if seen.mode["seerr_2_7"] else httpx.Response(200, json=library)
        if path.startswith("/api/v1/settings/jellyfin/library/") and seen.mode["seerr_2_7"]:
            return httpx.Response(404)
        if path == "/api/v1/settings/jellyfin/library" and seen.mode["seerr_2_7"]:
            return httpx.Response(200, json=library)
        if path == "/api/v1/settings/radarr" and request.method == "GET":
            return httpx.Response(200, json=[])
        if path == "/api/v1/settings/sonarr" and request.method == "GET":
            return httpx.Response(200, json=[{"id": 0, "is4k": False, "hostname": "old", "activeProfileName": "Mine"}]
                                  if seen.mode["sonarr_existing"] else [])
        if path.endswith("/test"):
            return httpx.Response(200, json={"profiles": [{"id": 1, "name": "Any"}, {"id": 4, "name": "HD-1080p"}],
                                             "rootFolders": seen.mode["radarr_folders"], "languageProfiles": None})
        if path.startswith("/api/v1/"):
            return httpx.Response(200, json={})
        return httpx.Response(404)

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        port, path = request.url.port, request.url.path
        if port == 8096:
            return jellyfin(request, path)
        if port == 5055:
            return jellyseerr(request, path)
        if port == 7878 and path == "/api/v3/rootfolder":
            return httpx.Response(201, json={"id": 1, "path": json.loads(request.content)["path"]})
        return httpx.Response(404)

    monkeypatch.setattr(media, "transport", httpx.MockTransport(handler))
    return seen


def _place(client, node_id, *service_ids):
    for sid in service_ids:
        assert client.post("/api/services/allocations", json={"service_id": sid, "node_id": node_id}).status_code == 200


@pytest.fixture
def nas(client):
    node = client.post("/api/nodes", json={"name": "NAS", "hostname": "10.0.0.5", "has_gpu": True,
                                           "gpu_vendor": "intel", "gpu_count": 1}).json()
    _place(client, node["id"], "jellyfin", "jellyseerr")
    assert client.put("/api/media/config", json={"jellyfin_api_key": "jfkey"}).status_code == 200
    return node


def test_keys_are_write_only_and_urls_come_from_the_planner(client, nas, servers):
    cfg = client.get("/api/media/config").json()
    assert cfg["has_jellyfin_api_key"] is True and cfg["jellyfin_api_key"] is None and cfg["jellyfin_url"] == ""
    assert client.put("/api/media/config", json={**cfg, "jellyfin_api_key": ""}).json()["has_jellyfin_api_key"]

    data = client.get("/api/media/status").json()
    jf, js = data["jellyfin"], data["jellyseerr"]
    assert jf["url"] == "http://10.0.0.5:8096" and jf["reachable"] and jf["version"] == "10.11.2"
    assert jf["counts"] == {"movies": 12, "series": 3, "episodes": 40}
    assert jf["libraries"][0]["name"] == "Movies"
    assert jf["sessions"] == [{"id": "s1", "user": "kid", "client": "Android TV", "device": "Shield",
                               "title": "Bluey - Pilot", "progress": 25, "paused": False, "play_method": "Transcode",
                               "hw_accel": "qsv", "transcode_reasons": ["AudioCodecNotSupported"]}]
    assert all(r.headers["authorization"] == 'MediaBrowser Token="jfkey"' for r in servers if r.url.port == 8096)
    # Reachable without a key, so the tab can offer setup.
    assert js["reachable"] and js["initialized"] is False and js["counts"] is None


def test_status_before_setup_never_errors(client):
    data = client.get("/api/media/status").json()
    assert "Place Jellyfin" in data["jellyfin"]["error"] and "Place Jellyseerr" in data["jellyseerr"]["error"]


def test_config_validation(client):
    assert client.put("/api/media/config", json={"jellyfin_url": "file:///etc/passwd"}).status_code == 422


def test_rejected_key_is_not_a_homeorch_401(client, nas, servers):
    servers.mode["jf_auth"] = False
    assert "rejected the API key" in client.get("/api/media/status").json()["jellyfin"]["error"]
    res = client.post("/api/media/jellyfin/scan")
    assert res.status_code == 502 and "rejected the API key" in res.json()["detail"]


def test_library_scan(client, nas, servers):
    assert client.post("/api/media/jellyfin/scan").status_code == 200
    assert servers[-1].url.path == "/Library/Refresh"
    assert client.post(f"/api/media/jellyfin/scan?library_id={'f' * 32}").status_code == 200
    assert servers[-1].url.path == f"/Items/{'f' * 32}/Refresh" and servers[-1].url.params["Recursive"] == "true"
    sent = len(servers)
    assert client.post("/api/media/jellyfin/scan?library_id=../System/Shutdown").status_code == 400
    assert len(servers) == sent


def test_users_disable_keeps_policy_and_spares_admins(client, nas, servers):
    data = client.get("/api/media/users").json()
    # No Jellyseerr key yet: membership is unknown rather than an error.
    assert [u["name"] for u in data["users"]] == ["admin", "kid"] and data["users"][1]["in_jellyseerr"] is None
    assert data["jellyseerr_error"]

    assert client.post(f"/api/media/users/{'b' * 32}/disable").status_code == 200
    assert json.loads(servers[-1].content) == {**JF_USERS[1]["Policy"], "IsDisabled": True}
    assert client.post(f"/api/media/users/{'a' * 32}/disable").status_code == 400
    assert client.post(f"/api/media/users/{'b' * 32}/delete").status_code == 400

    assert client.post("/api/media/users", json={"name": "guest", "password": "x"}).status_code == 200
    assert json.loads(servers[-1].content) == {"Name": "guest", "Password": "x"}


def test_jellyseerr_users_requests_and_import(client, nas, servers):
    client.put("/api/media/config", json={"jellyseerr_api_key": "seerrkey"})
    servers.mode["seerr_configured"] = True
    assert client.get("/api/media/status").json()["jellyseerr"]["counts"]["pending"] == 1
    assert [u["in_jellyseerr"] for u in client.get("/api/media/users").json()["users"]] == [True, False]

    assert client.post("/api/media/users/import", json={"ids": ["b" * 32]}).json()["message"].startswith("Imported 1")
    assert json.loads(servers[-1].content) == {"jellyfinUserIds": ["b" * 32]}
    assert client.post("/api/media/users/import", json={"ids": ["nope"]}).status_code == 400

    reqs = client.get("/api/media/requests").json()["requests"]
    assert reqs[0] == {"id": 7, "type": "movie", "status": "pending", "title": "The Matrix", "year": "1999",
                       "poster": "https://image.tmdb.org/t/p/w92/m.jpg", "requested_by": "kid",
                       "created_at": "2026-10-20T10:00:00.000Z", "seasons": []}
    assert reqs[1]["title"] == "TMDB 999" and reqs[1]["seasons"] == [1]  # lookup failed: falls back to the id
    assert client.get("/api/media/requests?filter=everything").status_code == 400

    assert client.post("/api/media/requests/7/approve").json()["message"] == "Approved request 7."
    assert servers[-1].url.path == "/api/v1/request/7/approve"
    assert client.post("/api/media/requests/7/delete").status_code == 400


def test_transcoding_follows_the_node_gpu(client, nas, servers):
    res = client.post("/api/media/jellyfin/transcoding")
    assert res.status_code == 200 and "QSV" in res.json()["message"]
    sent = json.loads(servers[-1].content)
    assert sent["HardwareAccelerationType"] == "qsv" and sent["EncoderPreset"] == "fast"  # rest kept
    assert sent["VaapiDevice"] == "/dev/dri/renderD128" and sent["EnableHardwareEncoding"] is True

    plain = client.post("/api/nodes", json={"name": "Pi", "hostname": "10.0.0.9"}).json()
    _place(client, plain["id"], "jellyfin")
    res = client.post("/api/media/jellyfin/transcoding")
    assert res.status_code == 400 and "no NVIDIA, Intel or AMD GPU" in res.json()["detail"]


def test_wire_runs_first_setup_and_connects_the_arrs(client, nas, servers, fake_executor):
    _place(client, nas["id"], "radarr", "sonarr")
    fake = fake_executor([(r"config\.xml", ex.CommandResult(0, CONFIG_XML, ""))])

    res = client.post("/api/media/wire", json={})
    assert res.status_code == 400 and "username and password" in res.json()["detail"]
    res = client.post("/api/media/wire", json={"username": "admin", "password": "wrong"})
    assert res.status_code == 502 and "use a Jellyfin administrator" in res.json()["detail"]

    res = client.post("/api/media/wire", json={"username": "admin", "password": "pw"})
    assert res.status_code == 200, res.text
    assert "added Radarr (HD-1080p, /movies)" in res.json()["message"] and "updated Sonarr" in res.json()["message"]
    assert client.get("/api/media/config").json()["has_jellyseerr_api_key"] is True

    calls = {(r.method, r.url.path): r for r in servers}
    login = json.loads(calls[("POST", "/api/v1/auth/jellyfin")].content)
    # Same node: Jellyseerr reaches Jellyfin over the compose network.
    assert login["hostname"] == "jellyfin" and login["port"] == 8096 and login["serverType"] == 2
    assert json.loads(calls[("PUT", f"/api/v1/settings/jellyfin/library/{'f' * 32}")].content) == {"enabled": True}
    assert fake.commands == ["cat /opt/homelab/radarr/config/config.xml", "cat /opt/homelab/sonarr/config/config.xml"]

    root = calls[("POST", "/api/v3/rootfolder")]
    assert root.headers["x-api-key"] == "0123456789abcdef0123456789abcdef" and json.loads(root.content) == {"path": "/movies"}
    radarr = json.loads(calls[("POST", "/api/v1/settings/radarr")].content)
    assert radarr["hostname"] == "radarr" and radarr["port"] == 7878 and radarr["activeProfileId"] == 4
    assert radarr["externalUrl"] == "http://10.0.0.5:7878" and radarr["isDefault"] is True
    sonarr = json.loads(calls[("PUT", "/api/v1/settings/sonarr/0")].content)
    assert sonarr["hostname"] == "sonarr" and sonarr["activeProfileName"] == "Mine"  # user's choice kept
    assert ("POST", "/api/v1/settings/initialize") in calls

    # Re-running uses the saved key and skips the login.
    logins = sum(1 for r in servers if r.url.path == "/api/v1/auth/jellyfin")
    assert client.post("/api/media/wire", json={}).status_code == 200
    assert sum(1 for r in servers if r.url.path == "/api/v1/auth/jellyfin") == logins


def test_wire_on_jellyseerr_2_7_syncs_libraries_with_query_params(client, nas, servers):
    client.put("/api/media/config", json={"jellyseerr_api_key": "seerrkey"})
    servers.mode.update(seerr_configured=True, seerr_2_7=True)
    res = client.post("/api/media/wire", json={})
    assert res.status_code == 200, res.text
    assert "(1 libraries)" in res.json()["message"]
    gets = [dict(r.url.params) for r in servers if r.url.path == "/api/v1/settings/jellyfin/library"]
    assert gets == [{"sync": "true"}, {"enable": "f" * 32}]
    assert not any(r.method == "PUT" and "/library/" in r.url.path for r in servers)


def test_wire_needs_a_started_arr(client, nas, servers, fake_executor):
    client.put("/api/media/config", json={"jellyseerr_api_key": "seerrkey"})
    _place(client, nas["id"], "radarr")
    fake_executor([(r"config\.xml", ex.CommandResult(1, "", "No such file or directory"))])
    res = client.post("/api/media/wire", json={})
    assert res.status_code == 400 and "Start Radarr once" in res.json()["detail"]

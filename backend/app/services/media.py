"""
Jellyfin and Jellyseerr (Seerr) over their REST APIs.

URLs default to where the planner placed each service, as seen from HomeOrch. The
Jellyfin API key is pasted once; the Jellyseerr key is fetched when HomeOrch signs in
to it with a Jellyfin admin (or pasted). Wiring Jellyseerr reads the Radarr/Sonarr
API keys from their ``config.xml`` on the node, so those need no pasting.
"""
import asyncio
import re
import shlex
from typing import Any, Dict, List, Optional, Tuple

import httpx

from app.models import MediaConfig, Node, ServiceAllocation, ServiceTemplate
from app.services import executor as ex
from app.services.compose_gen import RenderContext, host_port_for, resolve_service_endpoint
from app.services.jobs import _host_path

# Tests swap this for an httpx.MockTransport.
transport: Optional[httpx.AsyncBaseTransport] = None

JF, JS = "Jellyfin", "Jellyseerr"
JELLYFIN_ID_RE = re.compile(r"^[0-9a-f]{32}$")  # Jellyfin writes GUIDs without dashes
API_KEY_RE = re.compile(r"<ApiKey>\s*([0-9A-Za-z]+)\s*</ApiKey>")
# Node GPU vendor -> Jellyfin HardwareAccelerationType. QSV and VA-API both open the render node.
HW_ACCEL = {"nvidia": "nvenc", "intel": "qsv", "amd": "vaapi"}
MEDIA_SERVER_JELLYFIN, MEDIA_SERVER_NOT_CONFIGURED = 2, 4  # Jellyseerr's MediaServerType
REQUEST_STATUS = {1: "pending", 2: "approved", 3: "declined", 4: "failed", 5: "completed"}
REQUEST_FILTERS = {"pending", "approved", "processing", "available", "failed", "all"}
# Media folders inside the Radarr/Sonarr containers (their volumes in catalog.py).
ARR_ROOTS = {"radarr": "/movies", "sonarr": "/tv"}


class MediaError(Exception):
    def __init__(self, detail: str, status_code: int = 502):
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


def resolve_urls(cfg: MediaConfig, ctx: RenderContext) -> MediaConfig:
    """Fills empty URLs from where the planner placed each service."""
    def url(service_id: str, override: str) -> str:
        if override:
            return override.rstrip("/")
        host, port, placed = resolve_service_endpoint(ctx, service_id, None)
        return f"http://{host}:{port}" if placed else ""
    return cfg.model_copy(update={"jellyfin_url": url("jellyfin", cfg.jellyfin_url),
                                  "jellyseerr_url": url("jellyseerr", cfg.jellyseerr_url)})


def _client(url: str, headers: Dict[str, str]) -> httpx.AsyncClient:
    # Short connect timeout: the tab polls status, and a stopped container should fail fast.
    return httpx.AsyncClient(base_url=url, headers=headers, timeout=httpx.Timeout(15.0, connect=5.0), transport=transport)


def _jellyfin(cfg: MediaConfig) -> httpx.AsyncClient:
    if not cfg.jellyfin_url:
        raise MediaError("Place Jellyfin on a node in the planner, or set its URL in Media settings.", 400)
    if not cfg.jellyfin_api_key:
        raise MediaError("Paste a Jellyfin API key in Media settings (Jellyfin dashboard -> API Keys).", 400)
    return _client(cfg.jellyfin_url, {"Authorization": f'MediaBrowser Token="{cfg.jellyfin_api_key}"'})


def _seerr(cfg: MediaConfig, keyed: bool = True) -> httpx.AsyncClient:
    if not cfg.jellyseerr_url:
        raise MediaError("Place Jellyseerr on a node in the planner, or set its URL in Media settings.", 400)
    if keyed and not cfg.jellyseerr_api_key:
        raise MediaError("Run 'Wire up' with a Jellyfin admin login, or paste the Jellyseerr API key "
                         "(Jellyseerr Settings -> General) in Media settings.", 400)
    return _client(cfg.jellyseerr_url, {"X-Api-Key": cfg.jellyseerr_api_key} if cfg.jellyseerr_api_key else {})


async def _call(client: httpx.AsyncClient, name: str, method: str, path: str, *,
                denied: Optional[str] = None, missing_ok: bool = False, **kwargs: Any) -> Any:
    base = str(client.base_url).rstrip("/")
    try:
        res = await client.request(method, path, **kwargs)
    except httpx.HTTPError as exc:
        raise MediaError(f"Can't reach {name} at {base} ({type(exc).__name__}).")
    if res.status_code in (401, 403):
        # Never pass a 401 through: the dashboard would read it as HomeOrch's own login prompt.
        raise MediaError(denied or f"{name} rejected the API key. Check it in Media settings.")
    if res.status_code == 404 and missing_ok:
        return None
    if res.status_code >= 400:
        raise MediaError(f"{name} returned {res.status_code}: {res.text.strip()[:300]}")
    return res.json() if res.content else None


def _check_id(item_id: str) -> str:
    if not JELLYFIN_ID_RE.match(item_id):
        raise MediaError(f"Not a Jellyfin id: {item_id}", 400)
    return item_id


# ---------------------------------------------------------------------------
# Jellyfin
# ---------------------------------------------------------------------------

def _session(s: Dict[str, Any]) -> Dict[str, Any]:
    item, play = s["NowPlayingItem"], s.get("PlayState") or {}
    transcode = s.get("TranscodingInfo") or {}
    runtime = item.get("RunTimeTicks") or 0
    return {
        "id": s.get("Id"),
        "user": s.get("UserName"),
        "client": s.get("Client"),
        "device": s.get("DeviceName"),
        "title": f"{item['SeriesName']} - {item.get('Name')}" if item.get("SeriesName") else item.get("Name"),
        "progress": round(100 * (play.get("PositionTicks") or 0) / runtime) if runtime else None,
        "paused": bool(play.get("IsPaused")),
        "play_method": play.get("PlayMethod") or "DirectPlay",  # DirectPlay | DirectStream | Transcode
        "hw_accel": transcode.get("HardwareAccelerationType"),
        "transcode_reasons": transcode.get("TranscodeReasons") or [],
    }


async def jellyfin_status(cfg: MediaConfig) -> Dict[str, Any]:
    """Version, libraries and what is playing. Never raises: problems are reported in ``error``."""
    out: Dict[str, Any] = {"url": cfg.jellyfin_url, "reachable": False}
    try:
        async with _jellyfin(cfg) as c:
            info = await _call(c, JF, "GET", "/System/Info")
            counts = await _call(c, JF, "GET", "/Items/Counts")
            folders = await _call(c, JF, "GET", "/Library/VirtualFolders")
            sessions = await _call(c, JF, "GET", "/Sessions", params={"activeWithinSeconds": 960})
    except MediaError as exc:
        return {**out, "error": exc.detail}
    return {
        **out,
        "reachable": True,
        "error": None,
        "server_name": info.get("ServerName"),
        "version": info.get("Version"),
        "pending_restart": bool(info.get("HasPendingRestart")),
        "update_available": bool(info.get("HasUpdateAvailable")),
        "counts": {"movies": counts.get("MovieCount", 0), "series": counts.get("SeriesCount", 0),
                   "episodes": counts.get("EpisodeCount", 0)},
        "libraries": [{"id": f.get("ItemId"), "name": f.get("Name"), "type": f.get("CollectionType") or "mixed",
                       "locations": f.get("Locations") or [], "refreshing": f.get("RefreshStatus") == "Running"}
                      for f in folders],
        "sessions": [_session(s) for s in sessions if s.get("NowPlayingItem")],
    }


async def scan_library(cfg: MediaConfig, library_id: Optional[str]) -> str:
    async with _jellyfin(cfg) as c:
        if library_id is None:
            await _call(c, JF, "POST", "/Library/Refresh")
            return "Jellyfin is scanning all libraries."
        # Same as "Scan for new and updated files" in Jellyfin's library menu.
        await _call(c, JF, "POST", f"/Items/{_check_id(library_id)}/Refresh",
                    params={"Recursive": "true", "MetadataRefreshMode": "Default", "ImageRefreshMode": "Default"})
    return "Jellyfin is scanning the library."


async def users(cfg: MediaConfig) -> Dict[str, Any]:
    """Jellyfin users, each marked with whether it can sign in to Jellyseerr."""
    async with _jellyfin(cfg) as c:
        jf_users = await _call(c, JF, "GET", "/Users")
    in_seerr: Optional[set] = None
    seerr_error = None
    try:
        async with _seerr(cfg) as c:
            page = await _call(c, JS, "GET", "/api/v1/user", params={"take": 1000})
        in_seerr = {u.get("jellyfinUserId") for u in page.get("results", [])}
    except MediaError as exc:
        seerr_error = exc.detail
    return {
        "users": [{
            "id": u["Id"],
            "name": u.get("Name"),
            "admin": bool((u.get("Policy") or {}).get("IsAdministrator")),
            "disabled": bool((u.get("Policy") or {}).get("IsDisabled")),
            "last_active": u.get("LastActivityDate"),
            "in_jellyseerr": None if in_seerr is None else u["Id"] in in_seerr,
        } for u in jf_users],
        "jellyseerr_error": seerr_error,
    }


async def create_user(cfg: MediaConfig, name: str, password: str) -> str:
    async with _jellyfin(cfg) as c:
        await _call(c, JF, "POST", "/Users/New", json={"Name": name, "Password": password})
    return f"Created Jellyfin user {name}."


async def set_user_disabled(cfg: MediaConfig, user_id: str, disabled: bool) -> str:
    async with _jellyfin(cfg) as c:
        user = await _call(c, JF, "GET", f"/Users/{_check_id(user_id)}")
        policy = user.get("Policy") or {}
        if disabled and policy.get("IsAdministrator"):
            # Jellyfin refuses too, with a 403 the dashboard would misread as a bad key.
            raise MediaError("Administrators can't be disabled. Remove their admin rights in Jellyfin first.", 400)
        # The policy endpoint replaces the whole policy, so send it back with one field changed.
        await _call(c, JF, "POST", f"/Users/{user_id}/Policy", json={**policy, "IsDisabled": disabled})
    return f"{'Disabled' if disabled else 'Enabled'} Jellyfin user {user.get('Name')}."


async def setup_transcoding(cfg: MediaConfig, node: Node) -> str:
    accel = HW_ACCEL.get(node.gpu_vendor) if node.has_gpu else None
    if not accel:
        raise MediaError(f"{node.name} has no NVIDIA, Intel or AMD GPU set in HomeOrch. Edit the node to add it.", 400)
    async with _jellyfin(cfg) as c:
        encoding = await _call(c, JF, "GET", "/System/Configuration/encoding")
        encoding.update({
            "HardwareAccelerationType": accel,
            "VaapiDevice": "/dev/dri/renderD128",
            "EnableHardwareEncoding": True,
            # shortcut: every GPU Jellyfin supports decodes H.264/HEVC; turn on VP9/AV1 in Jellyfin if yours can.
            "HardwareDecodingCodecs": ["h264", "hevc"],
        })
        await _call(c, JF, "POST", "/System/Configuration/encoding", json=encoding)
    return (f"Jellyfin now transcodes with {accel.upper()} on {node.name}. "
            "Redeploy the node if Jellyfin was deployed before its GPU was set.")


# ---------------------------------------------------------------------------
# Jellyseerr
# ---------------------------------------------------------------------------

async def jellyseerr_status(cfg: MediaConfig) -> Dict[str, Any]:
    """Version, setup state and request counts. Never raises: problems are reported in ``error``."""
    out: Dict[str, Any] = {"url": cfg.jellyseerr_url, "reachable": False, "initialized": None, "counts": None}
    try:
        async with _seerr(cfg, keyed=False) as c:
            # Both are public, so the tab can show "needs setup" before there is an API key.
            public = await _call(c, JS, "GET", "/api/v1/settings/public")
            status = await _call(c, JS, "GET", "/api/v1/status")
            counts = (await _call(c, JS, "GET", "/api/v1/request/count")
                      if cfg.jellyseerr_api_key and public.get("initialized") else None)
    except MediaError as exc:
        return {**out, "error": exc.detail}
    return {
        **out,
        "reachable": True,
        "error": None,
        "version": status.get("version"),
        "update_available": bool(status.get("updateAvailable")),
        "initialized": bool(public.get("initialized")),
        "has_api_key": bool(cfg.jellyseerr_api_key),
        "counts": counts,
    }


async def _request_details(c: httpx.AsyncClient, request: Dict[str, Any]) -> Dict[str, Any]:
    kind = "movie" if request.get("type") == "movie" else "tv"
    try:
        return await _call(c, JS, "GET", f"/api/v1/{kind}/{int(request['media']['tmdbId'])}")
    except (MediaError, KeyError, TypeError, ValueError):
        return {}


async def requests(cfg: MediaConfig, filter_: str) -> List[Dict[str, Any]]:
    if filter_ not in REQUEST_FILTERS:
        raise MediaError(f"Unknown request filter: {filter_}", 400)
    async with _seerr(cfg) as c:
        page = await _call(c, JS, "GET", "/api/v1/request", params={"take": 50, "filter": filter_})
        results = page.get("results", [])
        # Requests carry only TMDB ids; Jellyseerr caches the titles behind these lookups.
        details = await asyncio.gather(*(_request_details(c, r) for r in results))
    return [{
        "id": r["id"],
        "type": r.get("type"),
        "status": REQUEST_STATUS.get(r.get("status"), "unknown"),
        "title": d.get("title") or d.get("name") or f"TMDB {(r.get('media') or {}).get('tmdbId')}",
        "year": (d.get("releaseDate") or d.get("firstAirDate") or "")[:4] or None,
        "poster": f"https://image.tmdb.org/t/p/w92{d['posterPath']}" if d.get("posterPath") else None,
        "requested_by": (r.get("requestedBy") or {}).get("displayName"),
        "created_at": r.get("createdAt"),
        "seasons": [s.get("seasonNumber") for s in r.get("seasons") or []],
    } for r, d in zip(results, details)]


async def set_request_status(cfg: MediaConfig, request_id: int, action: str) -> str:
    if action not in ("approve", "decline"):
        raise MediaError(f"Unsupported request action: {action}", 400)
    async with _seerr(cfg) as c:
        await _call(c, JS, "POST", f"/api/v1/request/{request_id}/{action}")
    return f"{'Approved' if action == 'approve' else 'Declined'} request {request_id}."


async def import_users(cfg: MediaConfig, ids: List[str]) -> str:
    for user_id in ids:
        _check_id(user_id)
    async with _seerr(cfg) as c:
        created = await _call(c, JS, "POST", "/api/v1/user/import-from-jellyfin", json={"jellyfinUserIds": ids})
    return f"Imported {len(created or [])} user(s) into Jellyseerr."


# ---------------------------------------------------------------------------
# Wiring Jellyseerr to Jellyfin, Radarr and Sonarr
# ---------------------------------------------------------------------------

def _jellyfin_for_seerr(ctx: RenderContext) -> Tuple[Node, str, int]:
    """Jellyseerr's node, and Jellyfin's host and port as Jellyseerr reaches it."""
    allocs = ctx.active_allocations
    if "jellyfin" not in allocs or "jellyseerr" not in allocs:
        raise MediaError("Place Jellyfin and Jellyseerr on nodes in the planner first.", 400)
    seerr_node = ctx.node_map[allocs["jellyseerr"].node_id]  # type: ignore[index]
    host, port, _ = resolve_service_endpoint(ctx, "jellyfin", seerr_node)
    return seerr_node, host, port or 8096


async def first_login(cfg: MediaConfig, ctx: RenderContext, username: str, password: str) -> str:
    """Signs in to Jellyseerr as a Jellyfin admin, running its first-time setup if needed. Returns its API key."""
    if not (username and password):
        raise MediaError("HomeOrch has no Jellyseerr API key yet: enter a Jellyfin administrator's "
                         "username and password (used once, not saved).", 400)
    _, host, port = _jellyfin_for_seerr(ctx)
    async with _seerr(cfg, keyed=False) as c:
        public = await _call(c, JS, "GET", "/api/v1/settings/public")
        body: Dict[str, Any] = {"username": username, "password": password, "email": username}
        if public.get("mediaServerType") == MEDIA_SERVER_NOT_CONFIGURED:
            # Jellyseerr refuses a hostname once its media server is set, so send it only on first setup.
            body.update({"hostname": host, "port": port, "urlBase": "", "useSsl": False,
                         "serverType": MEDIA_SERVER_JELLYFIN})
        await _call(c, JS, "POST", "/api/v1/auth/jellyfin", json=body,
                    denied=f"Jellyseerr could not sign in as {username}: use a Jellyfin administrator's login.")
        # The login's session cookie (kept by the client) authenticates this.
        main = await _call(c, JS, "GET", "/api/v1/settings/main")
    if not main.get("apiKey"):
        raise MediaError(f"{username} is not a Jellyseerr administrator, so its API key is hidden.", 400)
    return main["apiKey"]


def read_arr_api_key(node: Node, svc: ServiceTemplate, alloc: ServiceAllocation) -> str:
    config_dir = alloc.volume_overrides.get("/config") or next(
        (v.host_path for v in svc.storage_requirements if v.container_path == "/config"), None)
    if not config_dir:
        raise MediaError(f"{svc.name} has no /config volume, so HomeOrch can't find its API key.", 400)
    path = f"{_host_path(node, config_dir).rstrip('/')}/config.xml"
    with ex.get_executor(node) as executor:
        res = executor.run(f"cat {shlex.quote(path)}")
    match = API_KEY_RE.search(res.stdout) if res.ok else None
    if not match:
        raise MediaError(f"No API key in {path} on {node.name}. Start {svc.name} once so it writes its config.", 400)
    return match.group(1)


async def _wire_arr(c: httpx.AsyncClient, ctx: RenderContext, arr: str, seerr_node: Node) -> str:
    svc, alloc = ctx.catalog[arr], ctx.active_allocations[arr]
    node = ctx.node_map[alloc.node_id]  # type: ignore[index]
    api_key = await asyncio.to_thread(read_arr_api_key, node, svc, alloc)
    host, port, _ = resolve_service_endpoint(ctx, arr, seerr_node)
    external = f"http://{node.hostname}:{host_port_for(svc, alloc)}"
    conn = {"hostname": host, "port": port, "apiKey": api_key, "useSsl": False, "baseUrl": ""}

    existing = next((s for s in await _call(c, JS, "GET", f"/api/v1/settings/{arr}") if not s.get("is4k")), None)
    if existing:
        # Keep the profile, folder and tags the user picked; only refresh how to reach it.
        await _call(c, JS, "PUT", f"/api/v1/settings/{arr}/{existing['id']}", json={**existing, **conn, "externalUrl": external})
        return f"updated {svc.name}"

    test = await _call(c, JS, "POST", f"/api/v1/settings/{arr}/test", json=conn)
    profiles = test.get("profiles") or []
    if not profiles:
        raise MediaError(f"{svc.name} has no quality profiles.", 400)
    profile = next((p for p in profiles if p.get("name") == "HD-1080p"), profiles[0])
    folders = test.get("rootFolders") or []
    root = folders[0]["path"] if folders else ARR_ROOTS[arr]
    if not folders:
        # A fresh Radarr/Sonarr has no root folder, and Jellyseerr can't add media without one.
        async with _client(external, {"X-Api-Key": api_key}) as arr_client:
            await _call(arr_client, svc.name, "POST", "/api/v3/rootfolder", json={"path": root})

    body: Dict[str, Any] = {
        **conn, "name": svc.name, "activeProfileId": profile["id"], "activeProfileName": profile["name"],
        "activeDirectory": root, "is4k": False, "isDefault": True, "externalUrl": external,
        "syncEnabled": True, "preventSearch": False, "tags": [],
    }
    if arr == "radarr":
        body["minimumAvailability"] = "released"
    else:
        body.update({
            "activeAnimeProfileId": profile["id"], "activeAnimeProfileName": profile["name"],
            "activeAnimeDirectory": root, "animeTags": [], "enableSeasonFolders": True,
            # Sonarr v4 has no language profiles (null).
            "activeLanguageProfileId": ((test.get("languageProfiles") or [{}])[0]).get("id"),
        })
    await _call(c, JS, "POST", f"/api/v1/settings/{arr}", json=body)
    return f"added {svc.name} ({profile['name']}, {root})"


async def wire(cfg: MediaConfig, ctx: RenderContext) -> str:
    """Points Jellyseerr at Jellyfin and at Radarr/Sonarr where they are placed, then finishes its setup."""
    seerr_node, host, port = _jellyfin_for_seerr(ctx)
    async with _seerr(cfg) as c:
        await _call(c, JS, "POST", "/api/v1/settings/jellyfin",
                    json={"ip": host, "port": port, "useSsl": False, "urlBase": "", "externalHostname": cfg.jellyfin_url})
        libraries = await _call(c, JS, "POST", "/api/v1/settings/jellyfin/library/sync", missing_ok=True)
        if libraries is None:
            # Jellyseerr 2.7 (the catalog image) syncs and enables through query parameters; Seerr has the routes.
            libraries = await _call(c, JS, "GET", "/api/v1/settings/jellyfin/library", params={"sync": "true"})
            await _call(c, JS, "GET", "/api/v1/settings/jellyfin/library",
                        params={"enable": ",".join(lib["id"] for lib in libraries)})
        else:
            for lib in libraries:
                if not lib.get("enabled"):
                    await _call(c, JS, "PUT", f"/api/v1/settings/jellyfin/library/{lib['id']}", json={"enabled": True})
        done = [f"uses Jellyfin at {host}:{port} ({len(libraries)} libraries)"]
        for arr in ARR_ROOTS:
            if arr in ctx.active_allocations:
                done.append(await _wire_arr(c, ctx, arr, seerr_node))
        await _call(c, JS, "POST", "/api/v1/settings/initialize")
        # Marks what is already in Jellyfin as available instead of waiting for the nightly scan.
        await _call(c, JS, "POST", "/api/v1/settings/jobs/jellyfin-full-scan/run")
    return "Jellyseerr " + ", ".join(done) + "."

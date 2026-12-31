"""
Connectors for the built-in catalog: how Service Hub checks each service, where its API key
lives, which numbers go on its card and which buttons it gets.

A service without an entry here still gets a connector: an HTTP check of its first port, or a
container check when it publishes none (see ``connectors.connector_for``).
"""
from typing import Dict

from app.models import (
    BackupHint, ConnectorAction, CredentialSpec, HealthCheck, ServiceConnector, WidgetStat,
)

ARR_KEY = CredentialSpec(kind="config_file", file="/config/config.xml", pattern=r"<ApiKey>\s*([0-9A-Za-z]+)\s*</ApiKey>",
                         send_as="X-Api-Key")


def _arr(api: str, items_path: str, items_label: str, search: str, refresh: str) -> ServiceConnector:
    return ServiceConnector(
        health=HealthCheck(path="/ping"),
        credential=ARR_KEY,
        widgets=[
            WidgetStat(label=items_label, path=f"/api/{api}/{items_path}", field="#", format="count"),
            WidgetStat(label="Missing", path=f"/api/{api}/wanted/missing?pageSize=1", field="totalRecords", format="count"),
            WidgetStat(label="Queue", path=f"/api/{api}/queue?pageSize=1", field="totalRecords", format="count"),
            WidgetStat(label="Health issues", path=f"/api/{api}/health", field="#", format="count"),
        ],
        actions=[
            ConnectorAction(id="search-missing", label="Search missing", path=f"/api/{api}/command",
                            body={"name": search}, confirm=True),
            ConnectorAction(id="refresh", label="Refresh library", path=f"/api/{api}/command", body={"name": refresh}),
        ],
        backup=BackupHint(paths=["/config"]),
    )


BUILTIN_CONNECTORS: Dict[str, ServiceConnector] = {
    # --- Media ---
    "jellyfin": ServiceConnector(
        health=HealthCheck(path="/health"),
        credential=CredentialSpec(kind="media", file="jellyfin", send_as="Authorization",
                                  template='MediaBrowser Token="{key}"',
                                  help="Uses the Jellyfin API key saved in the Media tab."),
        widgets=[
            WidgetStat(label="Movies", path="/Items/Counts", field="MovieCount", format="count"),
            WidgetStat(label="Series", path="/Items/Counts", field="SeriesCount", format="count"),
            WidgetStat(label="Episodes", path="/Items/Counts", field="EpisodeCount", format="count"),
            WidgetStat(label="Active sessions", path="/Sessions?activeWithinSeconds=300", field="#", format="count"),
        ],
        actions=[ConnectorAction(id="scan", label="Scan libraries", path="/Library/Refresh")],
        backup=BackupHint(paths=["/config"]),
    ),
    "jellyseerr": ServiceConnector(
        health=HealthCheck(path="/api/v1/status"),
        credential=CredentialSpec(kind="media", file="jellyseerr", send_as="X-Api-Key",
                                  help="Uses the Jellyseerr API key from the Media tab (Wire up fetches it)."),
        widgets=[
            WidgetStat(label="Pending", path="/api/v1/request/count", field="pending", format="count"),
            WidgetStat(label="Processing", path="/api/v1/request/count", field="processing", format="count"),
            WidgetStat(label="Available", path="/api/v1/request/count", field="available", format="count"),
            WidgetStat(label="Requests", path="/api/v1/request/count", field="total", format="count"),
        ],
        backup=BackupHint(paths=["/app/config"]),
    ),
    # --- *arr ---
    "radarr": _arr("v3", "movie", "Movies", "MissingMoviesSearch", "RefreshMovie"),
    "sonarr": _arr("v3", "series", "Series", "MissingEpisodeSearch", "RefreshSeries"),
    "prowlarr": ServiceConnector(
        health=HealthCheck(path="/ping"),
        credential=ARR_KEY,
        widgets=[
            WidgetStat(label="Indexers", path="/api/v1/indexer", field="#", format="count"),
            WidgetStat(label="Apps", path="/api/v1/applications", field="#", format="count"),
            WidgetStat(label="Health issues", path="/api/v1/health", field="#", format="count"),
        ],
        actions=[ConnectorAction(id="test-indexers", label="Test indexers", path="/api/v1/indexer/testall")],
        backup=BackupHint(paths=["/config"]),
    ),
    "bazarr": ServiceConnector(
        health=HealthCheck(path="/"),
        credential=CredentialSpec(kind="config_file", file="/config/config/config.yaml",
                                  pattern=r"apikey:\s*['\"]?([0-9A-Za-z]{16,})", send_as="X-API-KEY"),
        widgets=[
            WidgetStat(label="Wanted episodes", path="/api/badges", field="episodes", format="count"),
            WidgetStat(label="Wanted movies", path="/api/badges", field="movies", format="count"),
            WidgetStat(label="Provider issues", path="/api/badges", field="providers", format="count"),
        ],
        backup=BackupHint(paths=["/config"]),
    ),
    "qbittorrent": ServiceConnector(health=HealthCheck(path="/"), backup=BackupHint(paths=["/config"])),
    "gluetun": ServiceConnector(health=HealthCheck(kind="container"), has_web=False,
                                backup=BackupHint(paths=["/gluetun"])),
    # --- LLMs and agents ---
    "ollama": ServiceConnector(
        health=HealthCheck(path="/api/version"),
        widgets=[
            WidgetStat(label="Models", path="/api/tags", field="models#", format="count"),
            WidgetStat(label="Loaded", path="/api/ps", field="models#", format="count"),
        ],
        has_web=False,
        backup=BackupHint(paths=[]),  # models, downloaded again when lost
    ),
    "open-webui": ServiceConnector(health=HealthCheck(path="/health"), backup=BackupHint(paths=["/app/backend/data"])),
    "vllm": ServiceConnector(
        health=HealthCheck(path="/health"),
        widgets=[WidgetStat(label="Models", path="/v1/models", field="data#", format="count")],
        has_web=False, backup=BackupHint(paths=[]),
    ),
    "llama-cpp": ServiceConnector(
        health=HealthCheck(path="/health"),
        widgets=[WidgetStat(label="Models", path="/v1/models", field="data#", format="count")],
        backup=BackupHint(paths=[]),
    ),
    "hermes-agent": ServiceConnector(health=HealthCheck(kind="tcp", port=8642), web_port=9119,
                                     backup=BackupHint(paths=["/opt/data"])),
    "pi-agent": ServiceConnector(health=HealthCheck(kind="container"), has_web=False,
                                 backup=BackupHint(paths=["/root/.pi", "/workspace"])),
    "lightrag": ServiceConnector(health=HealthCheck(path="/health"), backup=BackupHint(paths=["/app/data/rag_storage"])),
    "searxng": ServiceConnector(health=HealthCheck(path="/healthz"), backup=BackupHint(paths=["/etc/searxng"])),
    # --- ML ---
    "jupyterlab": ServiceConnector(health=HealthCheck(path="/api"), backup=BackupHint(paths=["/home/jovyan/work"])),
    "mlflow": ServiceConnector(health=HealthCheck(path="/health"), backup=BackupHint(paths=["/mlflow"])),
    # --- Databases ---
    "postgresql": ServiceConnector(health=HealthCheck(kind="tcp"), has_web=False,
                                   backup=BackupHint(paths=["/var/lib/postgresql/data"], stop=True)),
    "qdrant": ServiceConnector(
        health=HealthCheck(path="/healthz"),
        widgets=[WidgetStat(label="Collections", path="/collections", field="result.collections#", format="count")],
        web_path="/dashboard",
        backup=BackupHint(paths=["/qdrant/storage"], stop=True),
    ),
    # --- Privacy and network ---
    "vaultwarden": ServiceConnector(health=HealthCheck(path="/alive"), backup=BackupHint(paths=["/data"], stop=True)),
    "adguardhome": ServiceConnector(
        health=HealthCheck(kind="tcp", port=53),
        credential=CredentialSpec(kind="paste", send_as="basic",
                                  help="Your AdGuard Home login as user:password (the one you made in its setup)."),
        widgets=[
            WidgetStat(label="DNS queries", path="/control/stats", field="num_dns_queries", format="count"),
            WidgetStat(label="Blocked", path="/control/stats", field="num_blocked_filtering", format="count"),
            WidgetStat(label="Avg reply (s)", path="/control/stats", field="avg_processing_time", format="number"),
        ],
        web_port=80,
        backup=BackupHint(paths=["/opt/adguardhome/conf", "/opt/adguardhome/work"]),
    ),
    # --- Monitoring and management ---
    "uptime-kuma": ServiceConnector(health=HealthCheck(path="/"), backup=BackupHint(paths=["/app/data"], stop=True)),
    "portainer-server": ServiceConnector(health=HealthCheck(path="/api/system/status", port=9000),
                                         backup=BackupHint(paths=["/data"])),
    "portainer-agent": ServiceConnector(health=HealthCheck(kind="tcp"), has_web=False, backup=BackupHint(paths=[])),
    # --- Home ---
    "mosquitto": ServiceConnector(health=HealthCheck(kind="tcp"), has_web=False,
                                  backup=BackupHint(paths=["/mosquitto/data"])),
    "govee2mqtt": ServiceConnector(health=HealthCheck(path="/"), backup=BackupHint(paths=["/data"])),
    # --- Packs ---
    "immich-server": ServiceConnector(
        health=HealthCheck(path="/api/server/ping"),
        credential=CredentialSpec(kind="paste", send_as="x-api-key",
                                  help="An Immich API key (Account settings > API keys) with the "
                                       "server.statistics and job.create permissions."),
        widgets=[
            WidgetStat(label="Photos", path="/api/server/statistics", field="photos", format="count"),
            WidgetStat(label="Videos", path="/api/server/statistics", field="videos", format="count"),
            WidgetStat(label="Library size", path="/api/server/statistics", field="usage", format="bytes"),
        ],
        actions=[ConnectorAction(id="backup-db", label="Dump database now", path="/api/jobs",
                                 body={"name": "backup-database"})],
        # The library holds the photos and Immich's own nightly database dumps (backups/).
        backup=BackupHint(paths=["/data"]),
    ),
    "immich-machine-learning": ServiceConnector(health=HealthCheck(kind="container"), has_web=False,
                                                backup=BackupHint(paths=[])),  # models, downloaded again
    "immich-postgres": ServiceConnector(health=HealthCheck(kind="container"), has_web=False,
                                        backup=BackupHint(paths=["/var/lib/postgresql/data"], stop=True)),
    "immich-redis": ServiceConnector(health=HealthCheck(kind="container"), has_web=False,
                                     backup=BackupHint(paths=[])),
    "f1-race-replay": ServiceConnector(health=HealthCheck(path="/"), backup=BackupHint(paths=[])),
}

# Whether each service asks for a login as it ships, and how bad it is when someone on the network
# reaches it without one (the exposure audit reads both). "optional": it has a key or password, off by default.
_LOGIN = {
    "jellyfin": ("yes", "medium"), "jellyseerr": ("yes", "low"),
    "radarr": ("yes", "medium"), "sonarr": ("yes", "medium"), "prowlarr": ("yes", "medium"),
    "bazarr": ("optional", "medium"), "qbittorrent": ("yes", "medium"),
    "ollama": ("no", "medium"), "open-webui": ("yes", "medium"), "vllm": ("optional", "medium"),
    "llama-cpp": ("optional", "medium"), "hermes-agent": ("unknown", "high"), "lightrag": ("optional", "medium"),
    "searxng": ("no", "low"), "jupyterlab": ("yes", "high"), "mlflow": ("no", "medium"),
    "postgresql": ("yes", "high"), "qdrant": ("optional", "medium"),
    "vaultwarden": ("yes", "high"), "adguardhome": ("yes", "medium"),
    "uptime-kuma": ("yes", "low"), "portainer-server": ("yes", "high"), "portainer-agent": ("no", "high"),
    "mosquitto": ("yes", "medium"), "govee2mqtt": ("no", "low"), "f1-race-replay": ("no", "low"),
    "caddy": ("no", "low"),
}

BUILTIN_CONNECTORS["caddy"] = ServiceConnector(
    health=HealthCheck(kind="tcp", port=443), has_web=False, backup=BackupHint(paths=["/data", "/etc/caddy"]),
)

for _id, (_login, _risk) in _LOGIN.items():
    if _id in BUILTIN_CONNECTORS:
        BUILTIN_CONNECTORS[_id] = BUILTIN_CONNECTORS[_id].model_copy(update={"login": _login, "open_risk": _risk})

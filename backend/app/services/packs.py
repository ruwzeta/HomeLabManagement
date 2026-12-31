"""
Service packs: apps made of several containers that are installed together on one node.

A pack names catalog services (its members), the questions its install form asks (where the
photos go, say) and what to do in the app after the first deploy. Installing a pack writes one
allocation per member, all on the chosen node; deploying is then the usual Deploy step.

Members are ordinary catalog services, so the planner, Service Hub, backups and the compose
generator need nothing special for them. Members reach each other by container name on the
node's network, which is why a pack keeps them on one node.
"""
import posixpath
import re
from typing import Dict, List, Optional, Tuple

from app.models import (
    HOST_PATH_PATTERN, Node, PackInput, PackInstallRequest, PackMember, PackMemberStatus, PackView,
    PortMapping, ServiceAllocation, ServicePack, ServiceTemplate, VolumeMapping,
)


class PackError(Exception):
    def __init__(self, detail: str, status_code: int = 400):
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


IMMICH_VERSION = "v4"

# ---------------------------------------------------------------------------
# Member templates (added to the built-in catalog)
# ---------------------------------------------------------------------------

TEMPLATES: List[ServiceTemplate] = [
    # --- Immich (https://github.com/immich-app/immich/releases/latest/download/docker-compose.yml) ---
    ServiceTemplate(
        id="immich-server",
        name="Immich",
        category="media",
        description="Self-hosted Google Photos: phone backup, albums, sharing, maps, face and object search. "
                    "Install it with the Immich pack, which adds its database, cache and machine learning.",
        image=f"ghcr.io/immich-app/immich-server:{IMMICH_VERSION}",
        default_ports=[PortMapping(host=2283, container=2283, protocol="tcp")],
        min_ram_mb=2048,
        min_cpu_cores=2.0,
        storage_requirements=[
            VolumeMapping(host_path="./immich/library", container_path="/data", mode="rw"),
            VolumeMapping(host_path="./immich/cache", container_path="/cache", mode="rw"),
            VolumeMapping(host_path="/etc/localtime", container_path="/etc/localtime", mode="ro"),
        ],
        env_variables={
            "DB_HOSTNAME": "{{service:immich-postgres:host}}",
            "DB_USERNAME": "postgres",
            "DB_PASSWORD": "{{secret:immich_db_password}}",
            "DB_DATABASE_NAME": "immich",
            "REDIS_HOSTNAME": "{{service:immich-redis:host}}",
            "IMMICH_MACHINE_LEARNING_URL": "http://{{service:immich-machine-learning:host}}:3003",
            "TZ": "Etc/UTC",
        },
        dependencies=["immich-postgres", "immich-redis"],
        docs_url="https://docs.immich.app/",
        default_enabled=False,
        always_on=True,
    ),
    ServiceTemplate(
        id="immich-machine-learning",
        name="Immich Machine Learning",
        category="media",
        description="Face recognition, smart search and OCR for Immich. Uses the CUDA build on an NVIDIA node "
                    "and OpenVINO on Intel graphics; CPU otherwise.",
        image=f"ghcr.io/immich-app/immich-machine-learning:{IMMICH_VERSION}",
        gpu_images={
            "nvidia": f"ghcr.io/immich-app/immich-machine-learning:{IMMICH_VERSION}-cuda",
            "intel": f"ghcr.io/immich-app/immich-machine-learning:{IMMICH_VERSION}-openvino",
        },
        preferred_gpu_type="any",
        min_ram_mb=2048,
        min_cpu_cores=1.0,
        storage_requirements=[
            VolumeMapping(host_path="./immich/model-cache", container_path="/cache", mode="rw"),
        ],
        env_variables={"TZ": "Etc/UTC"},
        docs_url="https://docs.immich.app/features/ml-hardware-acceleration",
        default_enabled=False,
    ),
    ServiceTemplate(
        id="immich-postgres",
        name="Immich Database",
        category="database",
        description="Immich's own PostgreSQL with the VectorChord extension. Not shared with other apps.",
        image="ghcr.io/immich-app/postgres:19-vectorchord1.5.0",
        min_ram_mb=512,
        min_cpu_cores=0.5,
        shm_size="128mb",
        storage_requirements=[
            VolumeMapping(host_path="./immich/postgres", container_path="/var/lib/postgresql/data", mode="rw"),
        ],
        env_variables={
            "POSTGRES_PASSWORD": "{{secret:immich_db_password}}",
            "POSTGRES_USER": "postgres",
            "POSTGRES_DB": "immich",
            "POSTGRES_INITDB_ARGS": "--data-checksums",
        },
        docs_url="https://docs.immich.app/administration/postgres-standalone",
        default_enabled=False,
        always_on=True,
    ),
    ServiceTemplate(
        id="immich-redis",
        name="Immich Valkey",
        category="database",
        description="Job queue for Immich (Valkey, a Redis fork).",
        image="docker.io/valkey/valkey:9",
        min_ram_mb=128,
        min_cpu_cores=0.25,
        docs_url="https://valkey.io/",
        default_enabled=False,
        always_on=True,
    ),
]

# ---------------------------------------------------------------------------
# Packs
# ---------------------------------------------------------------------------

PACKS: List[ServicePack] = [
    ServicePack(
        id="immich",
        name="Immich",
        tagline="Your own Google Photos",
        description="Backs up photos and videos from your phones, with albums, shared links, a map, "
                    "and search by face, object or text in the picture.",
        main="immich-server",
        members=[
            PackMember(service_id="immich-server", role="App and web page"),
            PackMember(service_id="immich-postgres", role="Database"),
            PackMember(service_id="immich-redis", role="Job queue"),
            PackMember(service_id="immich-machine-learning", role="Face and smart search", optional=True,
                       skip_env={"IMMICH_MACHINE_LEARNING_ENABLED": "false",
                                 "IMMICH_MACHINE_LEARNING_URL": "http://localhost:3003"}),
        ],
        inputs=[
            PackInput(
                id="library", label="Photo library folder", default="./immich/library",
                service_id="immich-server", container_path="/data",
                help="Where your photos and videos are kept, on a disk with plenty of room. "
                     "Immich also writes a nightly database dump into its backups folder.",
            ),
            PackInput(
                id="database", label="Database folder", default="./immich/postgres",
                service_id="immich-postgres", container_path="/var/lib/postgresql/data",
                help="A local disk, SSD if you have one. Not a network share.",
            ),
            PackInput(
                id="tz", label="Time zone", kind="text", default="Etc/UTC",
                service_id="immich-server", env="TZ",
                help="For dates in Immich, e.g. America/Toronto.",
            ),
        ],
        next_steps=[
            "Open Immich and create the first account: it becomes the admin.",
            "Install the Immich app on your phone, sign in with the server address shown here, "
            "and turn on backup.",
            "For photo counts in Service Hub: in Immich go to Account settings > API keys, create a key "
            "with the server.statistics and job.create permissions, and paste it on Immich's card.",
            "In Backups, add a job for the photo library folder. It includes Immich's nightly "
            "database dumps.",
        ],
        docs_url="https://docs.immich.app/",
        gpu_note="Face and smart search run much faster on an NVIDIA or Intel GPU.",
    ),
]

PACK_MAP: Dict[str, ServicePack] = {p.id: p for p in PACKS}
PACK_MEMBER_IDS = {m.service_id for p in PACKS for m in p.members}


def get_packs() -> List[ServicePack]:
    return [p.model_copy(deep=True) for p in PACKS]


def get_pack(pack_id: str) -> ServicePack:
    pack = PACK_MAP.get(pack_id)
    if not pack:
        raise PackError(f"Unknown pack '{pack_id}'", 404)
    return pack.model_copy(deep=True)


def packs_of(service_id: str) -> List[ServicePack]:
    return [p for p in PACKS if any(m.service_id == service_id for m in p.members)]


# ---------------------------------------------------------------------------
# State
# ---------------------------------------------------------------------------

def pack_view(pack: ServicePack, catalog: Dict[str, ServiceTemplate],
              allocations: List[ServiceAllocation]) -> PackView:
    by_id = {a.service_id: a for a in allocations}
    statuses: List[PackMemberStatus] = []
    for m in pack.members:
        a = by_id.get(m.service_id)
        svc = catalog.get(m.service_id)
        statuses.append(PackMemberStatus(
            service_id=m.service_id, name=svc.name if svc else m.service_id, role=m.role,
            optional=m.optional, enabled=bool(a and a.enabled and a.node_id),
            node_id=a.node_id if a and a.enabled else None,
        ))
    on = [s for s in statuses if s.enabled]
    required_on = all(s.enabled for s in statuses if not s.optional)
    nodes = {s.node_id for s in on}
    if not on:
        state = "available"
    elif len(nodes) > 1:
        state = "split"
    elif required_on:
        state = "installed"
    else:
        state = "partial"
    values = {}
    for spec in pack.inputs:
        a = by_id.get(spec.service_id)
        if spec.kind == "path":
            values[spec.id] = (a.volume_overrides.get(spec.container_path) if a else None) or spec.default
        else:
            values[spec.id] = (a.env_overrides.get(spec.env) if a else None) or spec.default
    return PackView(**pack.model_dump(), state=state, values=values,
                    node_id=next(iter(nodes)) if len(nodes) == 1 else None, member_status=statuses)


def split_warnings(catalog: Dict[str, ServiceTemplate], allocations: List[ServiceAllocation]) -> List[str]:
    """One line per pack whose members ended up on different nodes (they only find each other
    by container name on one node)."""
    out = []
    for pack in PACKS:
        view = pack_view(pack, catalog, allocations)
        if view.state == "split":
            out.append(f"The {pack.name} pack's services are on different nodes; they only reach each "
                       f"other on one node. Move them together.")
    return out


# ---------------------------------------------------------------------------
# Install and remove
# ---------------------------------------------------------------------------

_HOST_PATH_RE = re.compile(HOST_PATH_PATTERN)
_TEXT_RE = re.compile(r"^[A-Za-z0-9._/+:@ -]{0,120}$")


def clean_host_path(value: str, label: str) -> str:
    value = value.strip()
    if value.startswith("~"):
        raise PackError(f"{label}: write the full path (e.g. /home/you/photos) instead of ~.")
    if not _HOST_PATH_RE.match(value) or ".." in value.split("/"):
        raise PackError(f"{label}: use a folder path such as /mnt/photos or ./immich/library "
                        f"(letters, digits, spaces, . _ - and / only).")
    normal = posixpath.normpath(value)
    if value.startswith("./"):
        normal = "./" + normal if normal != "." else "."
    if normal in ("/", "."):
        raise PackError(f"{label}: pick a folder, not the whole disk.")
    return normal.rstrip("/")


def _input_value(spec: PackInput, given: Optional[str]) -> str:
    value = (given if given is not None else spec.default).strip()
    if spec.kind == "path":
        return clean_host_path(value or spec.default, spec.label)
    if not _TEXT_RE.match(value):
        raise PackError(f"{spec.label}: letters, digits and . _ / + : @ - only.")
    return value


def plan_install(
    pack: ServicePack,
    req: PackInstallRequest,
    catalog: Dict[str, ServiceTemplate],
    allocations: List[ServiceAllocation],
    nodes: List[Node],
) -> Tuple[List[ServiceAllocation], List[str]]:
    """The allocations to save for `req`, and warnings worth showing. Raises PackError."""
    node = next((n for n in nodes if n.id == req.node_id), None)
    if not node:
        raise PackError(f"Unknown node '{req.node_id}'", 404)
    member_ids = {m.service_id for m in pack.members}
    unknown = [s for s in req.skip if s not in member_ids]
    if unknown:
        raise PackError(f"'{unknown[0]}' is not part of the {pack.name} pack.")
    required = [m.service_id for m in pack.members if not m.optional and m.service_id in req.skip]
    if required:
        raise PackError(f"{catalog[required[0]].name if required[0] in catalog else required[0]} "
                        f"can't be left out of the {pack.name} pack.")
    stray = [k for k in req.inputs if k not in {i.id for i in pack.inputs}]
    if stray:
        raise PackError(f"Unknown setting '{stray[0]}' for the {pack.name} pack.")
    missing = [m.service_id for m in pack.members if m.service_id not in catalog]
    if missing:
        raise PackError(f"The catalog has no '{missing[0]}' service.", 500)
    own = [m.service_id for m in pack.members if not catalog[m.service_id].builtin]
    if own:
        raise PackError(f"You already have your own service called '{own[0]}' in the catalog. Delete or "
                        f"rename it before installing the {pack.name} pack, so your setup isn't replaced.", 409)

    by_id = {a.service_id: a for a in allocations}
    warnings: List[str] = []
    out: List[ServiceAllocation] = []
    wanted = [m for m in pack.members if m.service_id not in req.skip]
    for m in wanted:
        old = by_id.get(m.service_id)
        if old and not old.managed:
            raise PackError(f"{catalog[m.service_id].name} is a container HomeOrch adopted; remove it from "
                            f"Service Hub before installing the pack.", 409)
        if old and old.enabled and old.node_id and old.node_id != node.id:
            moved_from = next((n.name for n in nodes if n.id == old.node_id), old.node_id)
            warnings.append(f"{catalog[m.service_id].name} moves from {moved_from} to {node.name}. "
                            f"Its data folder doesn't move with it.")
        alloc = ServiceAllocation(
            service_id=m.service_id, node_id=node.id, enabled=True,
            port_overrides=dict(old.port_overrides) if old else {},
            env_overrides=dict(old.env_overrides) if old else {},
            volume_overrides=dict(old.volume_overrides) if old else {},
        )
        out.append(alloc)

    allocs = {a.service_id: a for a in out}
    for spec in pack.inputs:
        target = allocs.get(spec.service_id)
        if not target:
            continue
        value = _input_value(spec, req.inputs.get(spec.id))
        if spec.kind == "path":
            target.volume_overrides[spec.container_path] = value
        else:
            target.env_overrides[spec.env] = value
            if spec.env == "TZ":
                # One time zone for the whole pack.
                for other in out:
                    if "TZ" in catalog[other.service_id].env_variables:
                        other.env_overrides["TZ"] = value

    main = allocs.get(pack.main)
    for m in pack.members:
        if m.service_id in req.skip:
            old = by_id.get(m.service_id)
            if old and old.enabled:
                out.append(old.model_copy(update={"enabled": False}))
            warnings.append(f"{m.role or catalog[m.service_id].name} is left out. You can add it later "
                            f"by installing the pack again.")
        if main and m.skip_env:
            for key, value in m.skip_env.items():
                if m.service_id in req.skip:
                    main.env_overrides[key] = value
                elif main.env_overrides.get(key) == value:
                    del main.env_overrides[key]

    gpu_member_on = any(catalog[a.service_id].preferred_gpu_type != "none" for a in out if a.enabled)
    if pack.gpu_note and gpu_member_on and (not node.has_gpu or node.gpu_vendor == "none"):
        warnings.append(f"{node.name} has no GPU listed, so this runs on the CPU. {pack.gpu_note}")
    for a in out:
        svc = catalog[a.service_id]
        if a.enabled and svc.always_on and node.os_type == "windows_wsl":
            warnings.append(f"{node.name} is a Windows desktop: {pack.name} is only reachable while it is on.")
            break
    return out, warnings


def plan_remove(
    pack: ServicePack, catalog: Dict[str, ServiceTemplate], allocations: List[ServiceAllocation],
) -> List[ServiceAllocation]:
    """Allocations that turn the pack's members off. Members another installed pack or enabled
    service still needs stay on. Data folders are left on disk."""
    by_id = {a.service_id: a for a in allocations}
    members = {m.service_id for m in pack.members}
    # Everything enabled services outside the pack still need, followed through dependencies
    # (a kept member keeps its own database too).
    needed_elsewhere = set()
    todo = [a.service_id for a in allocations if a.enabled and a.service_id not in members]
    while todo:
        svc = catalog.get(todo.pop())
        for dep in svc.dependencies if svc else []:
            if dep not in needed_elsewhere:
                needed_elsewhere.add(dep)
                todo.append(dep)
    out = []
    for sid in members:
        a = by_id.get(sid)
        if a and a.enabled and a.managed and sid not in needed_elsewhere:
            out.append(a.model_copy(update={"enabled": False}))
    return out

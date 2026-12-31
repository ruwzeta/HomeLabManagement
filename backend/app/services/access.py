"""
Access: a home name with HTTPS for every service, served by Caddy, with DNS records in AdGuard Home.

- **Names** are ``<name>.<domain>`` (``jellyfin.home.arpa`` by default). Each one points Caddy at the
  service's published web port on its node, the same address Service Hub opens.
- **Caddyfile**: written from the routes. With ``tls internal`` Caddy signs the names with its own
  certificate authority; each device trusts it once by installing the root certificate.
- **Apply** writes the file inside the running Caddy container, has Caddy validate it, then reloads.
  A file Caddy rejects never replaces the working one.
- **DNS**: the names go into AdGuard Home as DNS rewrites to Caddy's machine. HomeOrch remembers the
  records it added and only ever changes or removes those.
"""
import asyncio
import base64
import re
import shlex
from typing import Dict, List, Optional, Tuple

from app import database as db
from app.models import AccessConfig, AccessConfigUpdate, AccessRoute, AccessView, DnsChange, DnsPlan
from app.services import connectors, docker_ops, executor as ex
from app.services.connectors import ConnectorError, Target

SETTING = "access"
PROXY_ID = "caddy"
DNS_ID = "adguardhome"
ROOT_CERT = "/data/caddy/pki/authorities/local/root.crt"
_LABEL = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$")
APPLY_TIMEOUT = 60


class AccessError(ConnectorError):
    pass


async def get_config() -> AccessConfig:
    raw = await db.get_setting(SETTING)
    return AccessConfig.model_validate_json(raw) if raw else AccessConfig()


async def save_config(update: AccessConfigUpdate) -> AccessConfig:
    cfg = await get_config()
    data = update.model_dump(exclude_none=True)
    if "names" in data:
        names = {}
        for sid, name in data["names"].items():
            name = name.strip().lower()
            if name and not _LABEL.match(name):
                raise AccessError(f"'{name}' can't be a name: use letters, digits and dashes.", 400)
            if name:
                names[sid] = name
        data["names"] = names
    cfg = cfg.model_copy(update=data)
    taken: Dict[str, str] = {}
    for route in _routes(cfg, await connectors.targets()):
        if route.name in taken:
            raise AccessError(f"{route.service_name} and {taken[route.name]} would both be {route.name}.", 400)
        taken[route.name] = route.service_name
    await db.save_setting(SETTING, cfg.model_dump_json())
    return cfg


_FRIENDLY = {"adguardhome": "adguard", "portainer-server": "portainer", "f1-race-replay": "f1"}


def default_name(service_id: str) -> str:
    if service_id in _FRIENDLY:
        return _FRIENDLY[service_id]
    name = re.sub(r"[^a-z0-9-]+", "-", service_id.lower()).strip("-")[:63].strip("-")
    return name or "service"


def _upstream(t: Target) -> Optional[str]:
    url = t.web_url or ""
    m = re.match(r"^https?://([^/]+)", url)
    return m.group(1) if m else None


def _web_path(t: Target) -> str:
    m = re.match(r"^https?://[^/]+(/.*)?$", t.web_url or "")
    path = (m.group(1) if m else "") or "/"
    return "" if path == "/" else path


def _routes(cfg: AccessConfig, found: List[Target]) -> List[AccessRoute]:
    scheme = "http" if cfg.tls == "off" else "https"
    routes = []
    for t in found:
        if t.id == PROXY_ID or t.kind != "service":
            continue
        upstream = _upstream(t)
        if not upstream:
            continue
        name = f"{cfg.names.get(t.id) or default_name(t.id)}.{cfg.domain}"
        note = ""
        if t.connector.login in ("no", "optional"):
            note = "No login of its own: anyone who can open this name can use it."
        routes.append(AccessRoute(
            service_id=t.id, service_name=t.name, name=name, url=f"{scheme}://{name}{_web_path(t)}", upstream=upstream,
            node_name=t.node.name if t.node else "", enabled=t.id not in cfg.hidden,
            login=t.connector.login, note=note,
        ))
    if cfg.homeorch_upstream:
        name = f"{cfg.names.get('homeorch') or 'homeorch'}.{cfg.domain}"
        routes.insert(0, AccessRoute(service_id="homeorch", service_name="HomeOrch", name=name,
                                     url=f"{scheme}://{name}", upstream=cfg.homeorch_upstream,
                                     enabled="homeorch" not in cfg.hidden, login="yes"))
    return routes


def caddyfile(cfg: AccessConfig, routes: List[AccessRoute]) -> str:
    lines = ["# Written by HomeOrch (Access tab). Changes made here are replaced on the next Apply.", "{"]
    if cfg.tls == "internal":
        lines += ["\tlocal_certs", "\tskip_install_trust"]
    else:
        lines += ["\tauto_https off"]
    lines += ["}", ""]
    for r in routes:
        if not r.enabled:
            continue
        site = f"http://{r.name}" if cfg.tls == "off" else r.name
        lines += [f"# {r.service_name}" + (f" on {r.node_name}" if r.node_name else ""),
                  f"{site} {{", f"\treverse_proxy {r.upstream}", "}", ""]
    return "\n".join(lines)


def _host_of(t: Optional[Target]) -> Optional[str]:
    return t.node.hostname if t and t.node else None


def hosts_file(routes: List[AccessRoute], proxy_host: Optional[str]) -> str:
    if not proxy_host:
        return ""
    names = [r.name for r in routes if r.enabled]
    return "\n".join(f"{proxy_host}\t{n}" for n in names)


def _find(found: List[Target], sid: str) -> Optional[Target]:
    return next((t for t in found if t.id == sid), None)


async def view() -> AccessView:
    cfg = await get_config()
    found = await connectors.targets()
    routes = _routes(cfg, found)
    proxy, dns = _find(found, PROXY_ID), _find(found, DNS_ID)
    warnings = []
    if not proxy:
        warnings.append("Caddy isn't placed yet. Add 'Caddy (HTTPS names)' from Services > Catalog "
                        "on an always-on machine, deploy it, then come back to apply the names.")
    if proxy and dns and proxy.node and dns.node and proxy.node.id == dns.node.id:
        warnings.append("Caddy and AdGuard Home share a machine and both want port 80. Give AdGuard Home's "
                        "web port another host port in its placement before deploying Caddy.")
    if not cfg.domain.endswith((".home.arpa", ".lan", ".local", ".home", ".internal")) and cfg.domain not in (
            "home.arpa", "lan", "home", "internal"):
        warnings.append(f"HomeOrch only answers dotted names like homeorch.{cfg.domain} when they are listed in "
                        "HOMEORCH_ALLOWED_HOSTS or an API token is set (it is by default).")
    if cfg.domain.endswith(".local") or cfg.domain == "local":
        warnings.append(".local names belong to mDNS and often skip normal DNS. home.arpa is the standard choice.")
    host = _host_of(proxy)
    return AccessView(
        config=cfg, routes=routes, caddyfile=caddyfile(cfg, routes), hosts_file=hosts_file(routes, host),
        proxy={"service_id": PROXY_ID, "node_name": proxy.node.name, "host": host,  # type: ignore[union-attr]
               "health": connectors._state.get(PROXY_ID).status if connectors._state.get(PROXY_ID) else "unknown"}
        if proxy else None,
        dns={"service_id": DNS_ID, "node_name": dns.node.name if dns.node else "", "answer": host} if dns else None,
        warnings=warnings,
    )


# ---------------------------------------------------------------------------
# Applying the Caddyfile
# ---------------------------------------------------------------------------

def apply_command(container: str, content: str) -> str:
    """One docker exec: write the new file, validate it, swap it in, reload. Stops at the first failure."""
    blob = base64.b64encode(content.encode()).decode()
    script = (
        f"echo {blob} | base64 -d > /etc/caddy/Caddyfile.new"
        " && caddy validate --config /etc/caddy/Caddyfile.new --adapter caddyfile"
        " && mv /etc/caddy/Caddyfile.new /etc/caddy/Caddyfile"
        " && caddy reload --config /etc/caddy/Caddyfile --adapter caddyfile"
    )
    return f"docker exec {shlex.quote(container)} sh -c {shlex.quote(script)}"


def _run_in(t: Target, command: str, timeout: int = APPLY_TIMEOUT) -> ex.CommandResult:
    with ex.get_executor(t.node) as executor:  # type: ignore[arg-type]
        return executor.run(command, timeout=timeout)


async def _proxy() -> Tuple[Target, AccessView]:
    v = await view()
    t = _find(await connectors.targets(), PROXY_ID)
    if not t or not t.node or not t.container:
        raise AccessError("Place and deploy Caddy (HTTPS names) from the catalog first.", 400)
    docker_ops.validate_container_ref(t.container)
    return t, v


async def apply() -> str:
    t, v = await _proxy()
    res = await asyncio.to_thread(_run_in, t, apply_command(t.container, v.caddyfile))  # type: ignore[arg-type]
    if not res.ok:
        out = (res.stderr or res.stdout).strip()
        if "No such container" in out or "is not running" in out:
            raise AccessError(f"Caddy isn't running on {t.node.name}. Deploy it, then apply again.", 400)  # type: ignore[union-attr]
        raise AccessError(f"Caddy kept its old settings because it rejected the new ones: {out[-600:]}", 400)
    cfg = await get_config()
    cfg.applied_https = sorted(r.service_id for r in v.routes if r.enabled) if v.config.tls == "internal" else []
    await db.save_setting(SETTING, cfg.model_dump_json())
    count = sum(1 for r in v.routes if r.enabled)
    return f"Caddy on {t.node.name} now serves {count} name{'s' if count != 1 else ''}."  # type: ignore[union-attr]


async def root_certificate() -> bytes:
    t, _ = await _proxy()
    res = await asyncio.to_thread(_run_in, t, f"docker exec {shlex.quote(t.container)} cat {ROOT_CERT}", 20)  # type: ignore[arg-type]
    if not res.ok or "BEGIN CERTIFICATE" not in res.stdout:
        raise AccessError("Caddy hasn't made its certificate authority yet. Apply the names once with HTTPS on, "
                          "then try again.", 400)
    return res.stdout.encode()


# ---------------------------------------------------------------------------
# DNS records in AdGuard Home
# ---------------------------------------------------------------------------

def _under(name: str, domain: str) -> bool:
    return name == domain or name.endswith("." + domain)


def plan_dns(cfg: AccessConfig, routes: List[AccessRoute], answer: str, current: List[dict]) -> DnsPlan:
    want = {r.name: answer for r in routes if r.enabled}
    have: Dict[str, List[str]] = {}
    for rec in current:
        have.setdefault(str(rec.get("domain", "")).lower(), []).append(str(rec.get("answer", "")))
    mine = {(d, a) for d, a in cfg.managed_records}
    changes: List[DnsChange] = []
    for name, ans in want.items():
        answers = have.get(name, [])
        owned = [a for a in answers if (name, a) in mine]
        if ans in answers:
            changes.append(DnsChange(action="keep", domain=name, answer=ans))
        elif owned:
            changes.append(DnsChange(action="change", domain=name, answer=ans, old_answer=owned[0]))
        elif answers:
            # Someone else's record for the same name: leave it, but say why the name may not work.
            changes.append(DnsChange(action="conflict", domain=name, answer=ans, old_answer=answers[0]))
        else:
            changes.append(DnsChange(action="add", domain=name, answer=ans))
    # Only the exact records HomeOrch added; another answer someone put under the same name stays.
    for name, ans in sorted(mine):
        if name not in want and ans in have.get(name, []):
            changes.append(DnsChange(action="remove", domain=name, answer=ans))
    others = sum(1 for name, answers in have.items() for a in answers
                 if _under(name, cfg.domain) and (name, a) not in mine and want.get(name) != a)
    return DnsPlan(changes=changes, other_records=others)


async def _dns_target() -> Tuple[Target, AccessConfig, List[AccessRoute], str]:
    found = await connectors.targets()
    dns = _find(found, DNS_ID)
    proxy = _find(found, PROXY_ID)
    if not dns:
        raise AccessError("AdGuard Home isn't placed in HomeOrch, so HomeOrch can't add DNS records. Use the "
                          "hosts-file lines instead, or add AdGuard Home from the catalog.", 400)
    answer = _host_of(proxy)
    if not answer:
        raise AccessError("Place Caddy first: the names point at the machine it runs on.", 400)
    # A host name instead of an IP works too: AdGuard Home answers it as a CNAME.
    cfg = await get_config()
    return dns, cfg, _routes(cfg, found), answer


async def _rewrites(dns: Target) -> List[dict]:
    res = await connectors._api(dns, "GET", "/control/rewrite/list")
    try:
        data = res.json()
    except ValueError:
        raise AccessError("AdGuard Home's rewrite list isn't JSON.")
    return data if isinstance(data, list) else []


async def dns_plan() -> DnsPlan:
    dns, cfg, routes, answer = await _dns_target()
    return plan_dns(cfg, routes, answer, await _rewrites(dns))


async def dns_apply() -> DnsPlan:
    dns, cfg, routes, answer = await _dns_target()
    plan = plan_dns(cfg, routes, answer, await _rewrites(dns))
    mine = {(d, a) for d, a in cfg.managed_records}
    done = 0
    try:
        for c in plan.changes:
            if c.action in ("remove", "change"):
                old = c.answer if c.action == "remove" else c.old_answer
                await connectors._api(dns, "POST", "/control/rewrite/delete", {"domain": c.domain, "answer": old})
                mine.discard((c.domain, old))
                done += 1
            if c.action in ("add", "change"):
                await connectors._api(dns, "POST", "/control/rewrite/add", {"domain": c.domain, "answer": c.answer})
                mine.add((c.domain, c.answer))
                done += 1
    finally:
        # Saved even when a later request fails, so records already added stay HomeOrch's to change or remove.
        cfg.managed_records = [list(p) for p in sorted(mine)]
        await db.save_setting(SETTING, cfg.model_dump_json())
    plan.applied = True
    plan.message = "DNS records are already up to date." if not done else f"Made {done} change{'s' if done != 1 else ''} in AdGuard Home."
    return plan

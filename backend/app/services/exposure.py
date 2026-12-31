"""
Exposure audit: what each machine answers on, who can reach it, and which of those need a fix.

Three sources, read when the audit runs:

- **Containers**: ``docker ps`` port bindings on every node, matched to the services HomeOrch places
  or adopted, so each port knows whether its service asks for a login (``ServiceConnector.login``).
- **Host listeners**: ``ss -Htln`` on Linux nodes, for what runs outside Docker (SSH, a Docker API
  port, file shares, databases). Ports Docker already publishes are left to the container list.
- **The router**: its UPnP port forwards, asked over SSDP from HomeOrch's own network. Only forwards
  made through UPnP show up there; ones typed into the router's own page don't.
"""
import asyncio
import ipaddress
import logging
import re
import socket
import time
from datetime import datetime, timezone
from typing import Callable, Dict, List, Optional, Tuple
from urllib.parse import urljoin, urlparse
from xml.etree import ElementTree

import httpx

from app import database as db
from app.models import ExposedPort, ExposureFinding, ExposureReport, Node
from app.services import access, connectors, docker_ops, executor as ex
from app.context import build_render_context
from app.services.compose_gen import host_port_for, routed_via
from app.services.connectors import Target

logger = logging.getLogger(__name__)

SETTING = "exposure_last"
NODE_TIMEOUT = 20
SSDP_ADDR = ("239.255.255.250", 1900)
SSDP_WAIT = 2.0
MAX_FORWARDS = 128
_SEVERITY_ORDER = ["critical", "high", "medium", "low", "info"]

# Host ports worth naming when something outside Docker listens on them.
# port -> (what it is, severity when reachable on the network, what to do)
KNOWN_HOST_PORTS: Dict[int, Tuple[str, str, str]] = {
    2375: ("Docker API without TLS", "critical",
           "Anyone on your network can run containers as root on this machine. Remove the tcp://0.0.0.0:2375 "
           "host from Docker's settings; HomeOrch talks to Docker over SSH and doesn't need it."),
    5900: ("VNC screen sharing", "high", "VNC passwords are weak. Turn it off or use it only through a VPN."),
    6379: ("Redis", "high", "Redis has no password by default. Bind it to 127.0.0.1 or set requirepass."),
    27017: ("MongoDB", "high", "Bind it to 127.0.0.1 or turn on authorization."),
    3306: ("MySQL / MariaDB", "medium", "Bind it to 127.0.0.1 unless another machine needs it."),
    5432: ("PostgreSQL", "medium", "Bind it to 127.0.0.1 unless another machine needs it."),
    445: ("Windows file sharing (SMB)", "medium", "Fine at home; never forward it on the router."),
    139: ("NetBIOS file sharing", "medium", "Old SMB1 port. Turn it off if nothing needs it."),
    3389: ("Remote Desktop", "medium", "Never forward it on the router; reach it through a VPN instead."),
    11434: ("Ollama API", "medium", "Ollama has no login. Keep it at home, or bind it to 127.0.0.1."),
    19999: ("Netdata", "medium", "Netdata's dashboard has no login by default."),
    22: ("SSH", "info", "Fine at home. Use keys, and turn off password logins if you can."),
    2376: ("Docker API with TLS", "low", "Only clients with its certificates get in."),
    9090: ("Cockpit", "low", "Has its own login."),
    111: ("rpcbind", "low", "Only NFS needs it. Turn it off if you don't share folders over NFS."),
}

# Tests swap these.
ssdp_discover: Optional[Callable[[], List[str]]] = None
transport: Optional[httpx.BaseTransport] = None

_last: Optional[ExposureReport] = None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------

_DOCKER_PORT = re.compile(r"^(?P<ip>\[?[0-9a-fA-F.:]*\]?):(?P<host>\d+)(?:-\d+)?->(?P<cport>\d+)(?:-\d+)?/(?P<proto>tcp|udp)$")


def parse_docker_ports(ports: str) -> List[Tuple[str, int, int, str]]:
    """'0.0.0.0:8096->8096/tcp, [::]:8096->8096/tcp' -> [(bind, host port, container port, proto)], one per port."""
    seen = set()
    out = []
    for part in (p.strip() for p in ports.split(",")):
        m = _DOCKER_PORT.match(part)
        if not m:
            continue  # "53/udp": exposed but not published
        bind = m.group("ip").strip("[]") or "0.0.0.0"
        if bind == "::":
            bind = "0.0.0.0"
        key = (bind, int(m.group("host")), m.group("proto"))
        if key in seen:
            continue
        seen.add(key)
        out.append((bind, int(m.group("host")), int(m.group("cport")), m.group("proto")))
    return out


def parse_ss(output: str) -> List[Tuple[str, int]]:
    """``ss -Htln`` lines -> [(bind, port)] for listening TCP sockets, one per (bind, port)."""
    out: List[Tuple[str, int]] = []
    for line in output.splitlines():
        cols = line.split()
        if len(cols) < 4:
            continue
        local = next((c for c in cols if re.search(r":\d+$", c) and not c.endswith(":*")), None)
        if not local:
            continue
        host, _, port = local.rpartition(":")
        host = host.strip("[]").split("%")[0]
        if host in ("*", "::", ""):
            host = "0.0.0.0"
        item = (host, int(port))
        if item not in out:
            out.append(item)
    return out


def is_local_only(bind: str) -> bool:
    try:
        return ipaddress.ip_address(bind).is_loopback
    except ValueError:
        return bind == "localhost"


# ---------------------------------------------------------------------------
# Reading the nodes
# ---------------------------------------------------------------------------

IN_CONTAINER = "__homeorch_in_container__"
# A local node is HomeOrch's own machine; when HomeOrch runs in a container, ss would only see the container.
_LISTEN_CMD = (f"if [ -f /.dockerenv ] || [ -f /run/.containerenv ]; then echo {IN_CONTAINER}; "
               "else ss -Htln 2>/dev/null || netstat -tln 2>/dev/null; fi")


def _node_listeners(node: Node) -> Tuple[List, Optional[List[Tuple[str, int]]]]:
    """(running containers, host listeners or None when they couldn't be read)."""
    containers = docker_ops.list_containers(node, include_stopped=False)
    if node.os_type == "windows":
        return containers, None
    cmd = _LISTEN_CMD if node.connection_type == "local" else "ss -Htln 2>/dev/null || netstat -tln 2>/dev/null"
    with ex.get_executor(node, timeout=NODE_TIMEOUT) as executor:
        res = executor.run(cmd, timeout=NODE_TIMEOUT)
    if not res.ok or IN_CONTAINER in res.stdout or not res.stdout.strip():
        return containers, None
    return containers, parse_ss(res.stdout)


async def _read_nodes(nodes: List[Node]) -> Tuple[Dict[str, Tuple[List, List]], List[str]]:
    async def one(node: Node):
        try:
            return node.id, await asyncio.wait_for(asyncio.to_thread(_node_listeners, node), NODE_TIMEOUT + 5)
        except Exception as exc:  # noqa: BLE001 - one bad node must not stop the audit
            logger.info("Exposure audit couldn't read %s: %s", node.name, exc)
            return node.id, None
    results = await asyncio.gather(*(one(n) for n in nodes))
    names = {n.id: n.name for n in nodes}
    got = {nid: r for nid, r in results if r is not None}
    return got, [names[nid] for nid, r in results if r is None]


# ---------------------------------------------------------------------------
# The router (UPnP IGD)
# ---------------------------------------------------------------------------

def _ssdp() -> List[str]:
    msg = ("M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMAN: \"ssdp:discover\"\r\nMX: 2\r\n"
           "ST: urn:schemas-upnp-org:device:InternetGatewayDevice:1\r\n\r\n").encode()
    found: List[str] = []
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    try:
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
        sock.settimeout(0.5)
        sock.sendto(msg, SSDP_ADDR)
        end = time.monotonic() + SSDP_WAIT
        while time.monotonic() < end:
            try:
                data, _ = sock.recvfrom(4096)
            except socket.timeout:
                continue
            m = re.search(rb"(?im)^location:\s*(\S+)", data)
            if m and m.group(1).decode(errors="replace") not in found:
                found.append(m.group(1).decode(errors="replace"))
    finally:
        sock.close()
    return found


def _private_url(url: str) -> bool:
    try:
        host = urlparse(url).hostname or ""
        return ipaddress.ip_address(host).is_private
    except ValueError:
        return False


_NS = {"d": "urn:schemas-upnp-org:device-1-0"}


def control_urls(location: str, xml: str) -> List[Tuple[str, str]]:
    """(service type, absolute control URL) for each WAN connection service in a device description."""
    root = ElementTree.fromstring(xml)
    base = root.findtext("d:URLBase", default="", namespaces=_NS) or location
    out = []
    for svc in root.iter("{urn:schemas-upnp-org:device-1-0}service"):
        stype = svc.findtext("d:serviceType", default="", namespaces=_NS)
        if "WANIPConnection" in stype or "WANPPPConnection" in stype:
            out.append((stype, urljoin(base, svc.findtext("d:controlURL", default="", namespaces=_NS))))
    return out


def _soap_entry(client: httpx.Client, url: str, stype: str, index: int) -> Optional[Dict[str, str]]:
    body = (f'<?xml version="1.0"?><s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
            f's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body>'
            f'<u:GetGenericPortMappingEntry xmlns:u="{stype}"><NewPortMappingIndex>{index}</NewPortMappingIndex>'
            f'</u:GetGenericPortMappingEntry></s:Body></s:Envelope>')
    res = client.post(url, content=body, headers={
        "Content-Type": 'text/xml; charset="utf-8"', "SOAPAction": f'"{stype}#GetGenericPortMappingEntry"'})
    if res.status_code != 200:
        return None  # a SOAP fault (index out of range) ends the list
    fields = {}
    for name in ("NewRemoteHost", "NewExternalPort", "NewProtocol", "NewInternalPort", "NewInternalClient",
                 "NewEnabled", "NewPortMappingDescription"):
        m = re.search(rf"<{name}>([^<]*)</{name}>", res.text)
        fields[name] = m.group(1) if m else ""
    return fields


def router_forwards() -> Tuple[dict, List[Dict[str, str]]]:
    """({checked, reachable, detail}, forwards) from the router's UPnP service."""
    try:
        locations = (ssdp_discover or _ssdp)()
    except OSError as exc:
        return {"checked": True, "reachable": False, "detail": f"Couldn't send a UPnP search ({exc})."}, []
    locations = [loc for loc in locations if _private_url(loc)]
    if not locations:
        return {"checked": True, "reachable": False,
                "detail": "No router answered a UPnP search. Either UPnP is off on the router (good), or HomeOrch "
                          "runs where it can't see the home network (Docker Desktop on Windows can't). "
                          "Check the router's port forwarding page by hand."}, []
    forwards: List[Dict[str, str]] = []
    with httpx.Client(timeout=4.0, transport=transport, follow_redirects=False) as client:
        for loc in locations:
            try:
                urls = control_urls(loc, client.get(loc).text)
            except (httpx.HTTPError, ElementTree.ParseError):
                continue
            for stype, url in urls:
                if not _private_url(url):
                    continue
                for i in range(MAX_FORWARDS):
                    try:
                        entry = _soap_entry(client, url, stype, i)
                    except httpx.HTTPError:
                        break
                    if entry is None:
                        break
                    forwards.append(entry)
            if urls:
                n = len(forwards)
                return {"checked": True, "reachable": True, "forwards": n,
                        "detail": f"The router has UPnP on and lists {n} port forward{'s' if n != 1 else ''}. "
                                  "Forwards typed into its own page aren't in this list."}, forwards
    return {"checked": True, "reachable": False, "detail": "A UPnP device answered but isn't a router HomeOrch can read."}, []


# ---------------------------------------------------------------------------
# The audit
# ---------------------------------------------------------------------------

def _rank(severity: str) -> int:
    return _SEVERITY_ORDER.index(severity)


def _service_findings(t: Target, port: ExposedPort, proxied: bool) -> List[ExposureFinding]:
    c = t.connector
    where = f"port {port.port} on {port.node_name}"
    base = dict(node_name=port.node_name, service_id=t.id, port=port.port, bind=port.bind)
    if c.login == "no":
        return [ExposureFinding(
            severity=c.open_risk, title=f"{t.name} has no login",
            detail=f"Anyone on your network can use {t.name} at {where}.",
            fix="Keep it off the router's port forwards. Once single sign-on is set up, put it behind the login.",
            **base)]
    if c.login == "optional":
        return [ExposureFinding(
            severity="medium", title=f"{t.name} has its login turned off",
            detail=f"{t.name} can ask for a key or password, but doesn't by default. Anyone on your network can use it at {where}.",
            fix=f"Turn on {t.name}'s API key or password in its settings.", **base)]
    if c.login == "unknown":
        return [ExposureFinding(
            severity="low", title=f"Check whether {t.name} asks for a login",
            detail=f"HomeOrch doesn't know whether {t.name} at {where} has a login.", **base)]
    if c.has_web and not proxied and port.protocol == "tcp":
        return [ExposureFinding(
            severity="low", title=f"{t.name}'s login goes over plain HTTP",
            detail=f"Passwords typed into {t.name} at {where} cross your network unencrypted.",
            fix="Give it an HTTPS name in Access > Names.", **base)]
    return []


async def audit(check_router: bool = True) -> ExposureReport:
    global _last
    nodes = await db.get_all_nodes()
    found = await connectors.targets()
    by_container = {(t.node.id, t.container): t for t in found if t.node and t.container}
    cfg = await access.get_config()
    # Only what Caddy really serves over HTTPS: the last successful Apply, with HTTPS on, and Caddy still placed.
    placed = any(t.id == access.PROXY_ID for t in found)
    routed = {r.service_id for r in access._routes(cfg, found) if r.enabled}
    proxied_ids = routed & set(cfg.applied_https) if placed and cfg.tls == "internal" else set()
    names = {n.id: n for n in nodes}

    # Services sharing a gateway's network (the *arr stack behind Gluetun) publish their ports on the gateway.
    ctx = await build_render_context()
    via_gateway: Dict[Tuple[str, str, int], Target] = {}
    for t in found:
        if t.svc and t.node and t.alloc and t.alloc.managed:
            gw = routed_via(ctx, t.svc, t.node.id)
            if gw:
                for p in t.svc.default_ports:
                    via_gateway[(t.node.id, gw, host_port_for(t.svc, t.alloc, p.container) or p.host)] = t

    read, unreachable = await _read_nodes(nodes)
    ports: List[ExposedPort] = []
    findings: List[ExposureFinding] = []
    flagged_services = set()

    for nid, (containers, host) in read.items():
        node = names[nid]
        published = set()  # (bind, port) of TCP publications; Docker's own listener shows up on the host too
        for c in containers:
            for bind, hport, _cport, proto in parse_docker_ports(c.ports):
                if proto == "tcp":
                    published.add((bind, hport))
                t = by_container.get((nid, c.name))
                if (nid, c.name, hport) in via_gateway:
                    t = via_gateway[(nid, c.name, hport)]
                if is_local_only(bind):
                    continue
                port = ExposedPort(node_name=node.name, port=hport, protocol=proto, bind=bind, source="container",
                                   owner=c.name, service_id=t.id if t else None,
                                   login=t.connector.login if t else "unknown",
                                   proxied=bool(t and t.id in proxied_ids))
                ports.append(port)
                if t and t.id not in flagged_services and t.id != access.PROXY_ID:
                    new = _service_findings(t, port, port.proxied)
                    if new:
                        flagged_services.add(t.id)
                        findings += new
                elif not t and (nid, c.name) not in flagged_services:
                    flagged_services.add((nid, c.name))  # type: ignore[arg-type]
                    findings.append(ExposureFinding(
                        severity="info", title=f"{c.name} isn't managed by HomeOrch",
                        detail=f"It publishes port {hport} on {node.name}. The audit can't tell whether it has a login.",
                        fix="Adopt it in Service Hub so HomeOrch knows what it is.",
                        node_name=node.name, port=hport, bind=bind))
        if host is None:
            findings.append(ExposureFinding(
                severity="info", title=f"Couldn't list what else listens on {node.name}",
                detail="Only its Docker ports were checked. Services running outside Docker there "
                       "(SSH, file shares, a Docker API port) aren't in this audit.",
                fix="Add the machine as an SSH node to check it fully." if node.connection_type == "local" else "",
                node_name=node.name))
            host = []
        for bind, hport in host:
            if (bind, hport) in published or ("0.0.0.0", hport) in published or is_local_only(bind):
                continue
            label, severity, fix = KNOWN_HOST_PORTS.get(hport, ("", "", ""))
            ports.append(ExposedPort(node_name=node.name, port=hport, bind=bind, source="host", owner=label))
            if label:
                findings.append(ExposureFinding(
                    severity=severity, title=f"{label} is open on {node.name}",
                    detail=f"Port {hport} answers on {'every network' if bind == '0.0.0.0' else bind}.",
                    fix=fix, node_name=node.name, port=hport, bind=bind))

    router: dict = {"checked": False, "detail": "Not checked this time."}
    if check_router:
        router, forwards = await asyncio.to_thread(router_forwards)
        hosts = {n.hostname: n for n in nodes}
        for f in forwards:
            try:
                internal = int(f.get("NewInternalPort") or 0)
                external = int(f.get("NewExternalPort") or 0)
            except ValueError:
                continue
            client = f.get("NewInternalClient", "")
            node = hosts.get(client)
            match = next((p for p in ports if node and p.node_name == node.name and p.port == internal), None)
            t = next((x for x in found if match and x.id == match.service_id), None)
            risky = t is not None and (t.connector.login in ("no", "optional") or t.connector.open_risk == "high")
            what = f"{t.name} on {node.name}" if t and node else f"{client}:{internal}"
            ports.append(ExposedPort(node_name=node.name if node else client, port=external,
                                     protocol=(f.get("NewProtocol") or "tcp").lower(), bind="internet",
                                     source="router", owner=f.get("NewPortMappingDescription", ""),
                                     service_id=t.id if t else None, login=t.connector.login if t else "unknown"))
            findings.append(ExposureFinding(
                severity="critical" if risky else "high",
                title=f"The router opens port {external} to the internet",
                detail=f"It forwards to {what}" + (f" ({desc})" if (desc := f.get("NewPortMappingDescription", "")) and not (t and desc.lower() == t.name.lower()) else "")
                       + ". Anyone online can reach it.",
                fix="Remove the forward unless you mean it. To use services away from home, a VPN such as "
                    "Tailscale needs no open ports.",
                node_name=node.name if node else "", service_id=t.id if t else None, port=external, bind="internet"))
        if router.get("reachable"):
            findings.append(ExposureFinding(
                severity="low", title="UPnP is on at the router",
                detail="Any device or app at home can open ports to the internet without asking.",
                fix="Turn UPnP off in the router's settings unless a game console needs it.", bind="internet"))

    for name in unreachable:
        findings.append(ExposureFinding(severity="info", title=f"Couldn't check {name}",
                                        detail="HomeOrch couldn't reach it over SSH or Docker.", node_name=name))
    findings.sort(key=lambda f: (_rank(f.severity), f.node_name, f.port or 0))
    ports.sort(key=lambda p: (p.source != "router", p.node_name, p.port))
    counts = {s: sum(1 for f in findings if f.severity == s) for s in _SEVERITY_ORDER}
    _last = ExposureReport(checked_at=_now(), findings=findings, ports=ports, router=router,
                           unreachable_nodes=unreachable, counts=counts)
    await db.save_setting(SETTING, _last.model_dump_json())
    return _last


async def last() -> Optional[ExposureReport]:
    global _last
    if _last is None:
        raw = await db.get_setting(SETTING)
        _last = ExposureReport.model_validate_json(raw) if raw else None
    return _last

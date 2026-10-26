"""Homelab documentation: one list of nodes and devices with their hardware, addresses and uplinks,
plus Markdown notes pages, exportable as a single Markdown file."""
import ipaddress
from collections import defaultdict
from datetime import date, timedelta
from typing import Dict, List, Optional

from app.database import get_all_allocations, get_all_nodes, list_docs, load_catalog
from app.models import (
    DocEntry, DocIssue, DocNodeFacts, DocPage, DocService, DocsOverview, Node, NodeDocInfo,
)

KIND_LABELS = {
    "router": "Router", "modem": "Modem", "switch": "Switch", "access_point": "Access point",
    "firewall": "Firewall", "server": "Server", "nas": "NAS", "desktop": "Desktop", "laptop": "Laptop",
    "vm": "Virtual machine", "phone": "Phone", "tablet": "Tablet", "tv": "TV", "console": "Console",
    "iot": "Smart home", "printer": "Printer", "ups": "UPS", "other": "Other",
}
ASSIGNMENT_LABELS = {"static": "Static", "reserved": "DHCP reservation", "dhcp": "DHCP", "unknown": ""}
WARRANTY_SOON_DAYS = 30


def _is_ip(value: str) -> bool:
    try:
        ipaddress.ip_address(value)
        return True
    except ValueError:
        return False


def _url_host(host: str) -> str:
    return f"[{host}]" if ":" in host else host


def _gpu_summary(node: Node) -> str:
    if not node.has_gpu or node.gpu_vendor == "none":
        return "None"
    count = f"{node.gpu_count}× " if node.gpu_count > 1 else ""
    vram = f" ({node.gpu_vram_gb:g} GB)" if node.gpu_vram_gb else ""
    return f"{count}{node.gpu_info}{vram}"


def sort_key(entry: DocEntry):
    if entry.ip:
        addr = ipaddress.ip_address(entry.ip)
        return (0, addr.version, int(addr), entry.name.lower())
    return (1, 0, 0, entry.name.lower())


async def _node_services() -> Dict[str, list]:
    """Enabled services per node, with their published (host) ports."""
    catalog = {svc.id: svc for svc in await load_catalog()}
    by_node: Dict[str, list] = defaultdict(list)
    for alloc in await get_all_allocations():
        svc = catalog.get(alloc.service_id)
        if svc and alloc.enabled and alloc.node_id:
            ports = [(alloc.port_overrides.get(p.container, p.host), p.protocol) for p in svc.default_ports]
            by_node[alloc.node_id].append((svc, ports))
    return by_node


def _doc_service(svc, ports, host: str) -> DocService:
    # Databases and the like publish ports that aren't web pages.
    web_port = None if svc.category == "database" else next((p for p, proto in ports if proto == "tcp"), None)
    return DocService(
        id=svc.id,
        name=svc.name,
        ports=[f"{port}/{proto}" for port, proto in ports],
        url=f"http://{_url_host(host)}:{web_port}" if web_port and host else None,
    )


async def list_entries() -> List[DocEntry]:
    nodes = await get_all_nodes()
    infos = {info.node_id: info for info in await list_docs("doc_node_info")}
    services = await _node_services()
    entries: List[DocEntry] = []
    for node in nodes:
        info = infos.get(node.id) or NodeDocInfo(node_id=node.id, notes=node.notes or "")
        ip, ip_source = (info.ip, "docs") if info.ip else (
            (node.hostname, "node") if _is_ip(node.hostname) else ("", "none"))
        host = ip or node.hostname
        node_services = sorted((_doc_service(svc, ports, host) for svc, ports in services.get(node.id, [])),
                               key=lambda s: s.name.lower())
        fields = info.model_dump(exclude={"node_id", "updated_at", "ip"})
        entries.append(DocEntry(
            id=node.id, source="node", name=node.name, ip=ip, ip_source=ip_source, updated_at=info.updated_at,
            node=DocNodeFacts(
                hostname=node.hostname, os_type=node.os_type, status=node.status, cpu_cores=node.cpu_cores,
                ram_gb=node.ram_gb, disk_gb=node.disk_gb, gpu=_gpu_summary(node),
                docker_version=node.docker_version, last_checked=node.last_checked, services=node_services,
            ),
            **fields,
        ))
    for device in await list_docs("doc_devices"):
        fields = device.model_dump(exclude={"created_at"})
        entries.append(DocEntry(source="device", ip_source="docs" if device.ip else "none", **fields))
    entries.sort(key=sort_key)
    return entries


def find_issues(entries: List[DocEntry], today: Optional[date] = None) -> List[DocIssue]:
    today = today or date.today()
    issues: List[DocIssue] = []
    by_id = {e.id: e for e in entries}

    by_ip: Dict[str, List[DocEntry]] = defaultdict(list)
    for e in entries:
        if e.ip:
            by_ip[e.ip].append(e)
    for ip, same in by_ip.items():
        if len(same) > 1:
            names = ", ".join(e.name for e in same)
            issues.append(DocIssue(kind="duplicate_ip", entry_ids=[e.id for e in same],
                                   message=f"{ip} is listed for {names}."))

    looped: set = set()
    for e in entries:
        if e.connected_to and e.connected_to not in by_id:
            issues.append(DocIssue(kind="missing_link", entry_ids=[e.id],
                                   message=f"{e.name} is linked to something that no longer exists."))
            continue
        seen = [e.id]
        cur = by_id.get(e.connected_to or "")
        while cur is not None:
            if cur.id in seen:
                loop = seen[seen.index(cur.id):]
                if not looped.intersection(loop):
                    looped.update(loop)
                    names = " → ".join(by_id[i].name for i in loop + [cur.id])
                    issues.append(DocIssue(kind="link_loop", entry_ids=loop,
                                           message=f"These uplinks go round in a circle: {names}."))
                break
            seen.append(cur.id)
            cur = by_id.get(cur.connected_to or "")

    for e in entries:
        if not e.warranty_until:
            continue
        ends = date.fromisoformat(e.warranty_until)
        if ends < today:
            issues.append(DocIssue(kind="warranty", entry_ids=[e.id],
                                   message=f"{e.name}'s warranty ended on {e.warranty_until}."))
        elif ends <= today + timedelta(days=WARRANTY_SOON_DAYS):
            issues.append(DocIssue(kind="warranty", entry_ids=[e.id],
                                   message=f"{e.name}'s warranty ends on {e.warranty_until}."))
    return issues


async def overview() -> DocsOverview:
    entries = await list_entries()
    return DocsOverview(entries=entries, issues=find_issues(entries))


async def list_pages() -> List[DocPage]:
    pages = await list_docs("doc_pages")
    pages.sort(key=lambda p: p.updated_at, reverse=True)
    return pages


# ---------------------------------------------------------------------------
# Markdown export
# ---------------------------------------------------------------------------

def _cell(value: str) -> str:
    return (value or "").replace("\\", "\\\\").replace("|", "\\|").replace("\n", " ") or "–"


def _mermaid_label(value: str) -> str:
    return value.replace('"', "'").replace("\n", " ")


def mermaid_diagram(entries: List[DocEntry]) -> str:
    """The uplink tree as a Mermaid flowchart (renders on GitHub, Obsidian, Docmost and Notion)."""
    ids = {e.id: f"n{i}" for i, e in enumerate(entries)}
    lines = ["graph TD"]
    for e in entries:
        label = _mermaid_label(e.name + (f"<br/>{e.ip}" if e.ip else ""))
        lines.append(f'    {ids[e.id]}["{label}"]')
    for e in entries:
        if e.connected_to in ids:
            arrow = "-.-" if e.link == "wifi" else "---"
            port = f"|{_mermaid_label(e.port)}|" if e.port else ""
            lines.append(f"    {ids[e.connected_to]} {arrow}{port} {ids[e.id]}")
    return "\n".join(lines)


def _demote_headings(markdown: str) -> str:
    """Pushes a page's own headings below the export's "### <page title>" level, leaving code blocks alone."""
    lines, fenced = [], False
    for line in markdown.splitlines():
        if line.lstrip().startswith(("```", "~~~")):
            fenced = not fenced
        elif not fenced and line.startswith("#"):
            line = "###" + line
        lines.append(line)
    return "\n".join(lines)


def export_markdown(entries: List[DocEntry], pages: List[DocPage], issues: List[DocIssue], today: date) -> str:
    by_id = {e.id: e for e in entries}
    out = [f"# Homelab documentation\n\n_Exported from HomeOrch on {today.isoformat()}._\n"]

    if issues:
        out.append("## Things to check\n")
        out.extend(f"- {i.message}" for i in issues)
        out.append("")

    out.append("## IP assignments\n")
    out.append("| Name | IP | Assignment | MAC | VLAN | Type | Location | Uplink |")
    out.append("| --- | --- | --- | --- | --- | --- | --- | --- |")
    for e in entries:
        uplink = by_id[e.connected_to].name if e.connected_to in by_id else ""
        if uplink and e.port:
            uplink += f" ({e.port})"
        out.append("| " + " | ".join(_cell(v) for v in (
            e.name, e.ip, ASSIGNMENT_LABELS[e.ip_assignment] if e.ip else "", e.mac, e.vlan, KIND_LABELS[e.kind], e.location, uplink,
        )) + " |")
    out.append("")

    if any(e.connected_to for e in entries):
        out.append("## Network diagram\n")
        out.append("```mermaid\n" + mermaid_diagram(entries) + "\n```\n")

    out.append("## Hardware\n")
    for e in sorted(entries, key=lambda x: x.name.lower()):
        out.append(f"### {e.name}\n")
        facts = [("Type", KIND_LABELS[e.kind])]
        if e.node:
            facts += [
                ("Managed by HomeOrch", f"yes, {e.node.status}"),
                ("Hostname", e.node.hostname),
                ("OS", e.node.os_type),
                ("CPU", f"{e.node.cpu_cores} cores"),
                ("RAM", f"{e.node.ram_gb:g} GB"),
                ("Disk", f"{e.node.disk_gb:g} GB"),
                ("GPU", e.node.gpu),
            ]
            if e.node.docker_version:
                facts.append(("Docker", e.node.docker_version))
        facts += [
            ("IP", e.ip), ("MAC", e.mac), ("Location", e.location),
            ("Make and model", " ".join(v for v in (e.manufacturer, e.model) if v)),
            ("Serial", e.serial), ("Bought", e.purchase_date), ("Warranty until", e.warranty_until),
        ]
        out.extend(f"- **{label}:** {value}" for label, value in facts if value)
        if e.specs:
            out.append(f"\n{e.specs}")
        if e.node and e.node.services:
            out.append("\n**Services**\n")
            out.extend(f"- {s.name}: {', '.join(s.ports) or 'no published ports'}" for s in e.node.services)
        if e.notes:
            out.append(f"\n{e.notes.strip()}")
        out.append("")

    if pages:
        out.append("## Notes\n")
        for page in sorted(pages, key=lambda p: p.title.lower()):
            out.append(f"### {page.title}\n")
            about = [by_id[i].name for i in page.entry_ids if i in by_id]
            meta = []
            if about:
                meta.append("About: " + ", ".join(about))
            if page.tags:
                meta.append("Tags: " + ", ".join(page.tags))
            meta.append(f"Updated {page.updated_at[:10]}")
            out.append(f"_{' · '.join(meta)}_\n")
            out.append(_demote_headings(page.body.strip()) + "\n")
    return "\n".join(out).rstrip() + "\n"


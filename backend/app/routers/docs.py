import uuid
from datetime import date
from typing import List

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response

from app.context import require_node
from app.database import delete_doc, get_doc, now_iso, save_doc, unlink_doc_entry
from app.models import DocDevice, DocDeviceCreate, DocFields, DocPage, DocPageCreate, DocsOverview, NodeDocInfo
from app.services import docs

router = APIRouter(prefix="/api/docs", tags=["Docs"])


async def _check_links(entry_id: str, fields: DocFields) -> None:
    if not fields.connected_to:
        return
    if fields.connected_to == entry_id:
        raise HTTPException(status_code=400, detail="A device can't be its own uplink")
    ids = {e.id for e in await docs.list_entries()}
    if fields.connected_to not in ids:
        raise HTTPException(status_code=400, detail="The uplink must be one of your nodes or devices")


async def _check_page_links(payload: DocPageCreate) -> None:
    ids = {e.id for e in await docs.list_entries()}
    unknown = [i for i in payload.entry_ids if i not in ids]
    if unknown:
        raise HTTPException(status_code=400, detail=f"Unknown node or device: {', '.join(unknown)}")


@router.get("", response_model=DocsOverview)
async def get_overview():
    return await docs.overview()


@router.put("/nodes/{node_id}", response_model=NodeDocInfo)
async def save_node_details(node_id: str, payload: DocFields):
    await require_node(node_id)
    await _check_links(node_id, payload)
    info = NodeDocInfo(node_id=node_id, updated_at=now_iso(), **payload.model_dump())
    return await save_doc("doc_node_info", info)


@router.post("/devices", response_model=DocDevice)
async def create_device(payload: DocDeviceCreate):
    device_id = f"dev-{uuid.uuid4().hex[:8]}"
    await _check_links(device_id, payload)
    now = now_iso()
    return await save_doc("doc_devices", DocDevice(id=device_id, created_at=now, updated_at=now,
                                                   **payload.model_dump()))


@router.put("/devices/{device_id}", response_model=DocDevice)
async def update_device(device_id: str, payload: DocDeviceCreate):
    existing = await get_doc("doc_devices", device_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Device not found")
    await _check_links(device_id, payload)
    return await save_doc("doc_devices", DocDevice(id=device_id, created_at=existing.created_at,
                                                   updated_at=now_iso(), **payload.model_dump()))


@router.delete("/devices/{device_id}")
async def delete_device(device_id: str):
    if not await delete_doc("doc_devices", device_id):
        raise HTTPException(status_code=404, detail="Device not found")
    await unlink_doc_entry(device_id)
    return {"message": "Device removed"}


@router.get("/pages", response_model=List[DocPage])
async def list_pages():
    return await docs.list_pages()


@router.post("/pages", response_model=DocPage)
async def create_page(payload: DocPageCreate):
    await _check_page_links(payload)
    now = now_iso()
    page = DocPage(id=uuid.uuid4().hex[:10], created_at=now, updated_at=now, **payload.model_dump())
    return await save_doc("doc_pages", page)


@router.put("/pages/{page_id}", response_model=DocPage)
async def update_page(page_id: str, payload: DocPageCreate):
    existing = await get_doc("doc_pages", page_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Page not found")
    await _check_page_links(payload)
    page = DocPage(id=page_id, created_at=existing.created_at, updated_at=now_iso(), **payload.model_dump())
    return await save_doc("doc_pages", page)


@router.delete("/pages/{page_id}")
async def delete_page(page_id: str):
    if not await delete_doc("doc_pages", page_id):
        raise HTTPException(status_code=404, detail="Page not found")
    return {"message": "Page deleted"}


@router.get("/export.md")
async def export_markdown():
    """Everything in the docs as one Markdown file, as a backup or to import into Notion or Docmost."""
    overview = await docs.overview()
    today = date.today()
    body = docs.export_markdown(overview.entries, await docs.list_pages(), overview.issues, today)
    return Response(
        content=body,
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename=homelab-docs-{today.isoformat()}.md"},
    )

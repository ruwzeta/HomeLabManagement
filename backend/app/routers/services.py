from typing import List

from fastapi import APIRouter, HTTPException

from app.database import (
    delete_custom_service,
    get_all_allocations,
    get_custom_services,
    get_all_nodes,
    load_catalog,
    save_allocation,
    save_custom_service,
)
from app.models import ComposeImportRequest, ComposeImportResult, ServiceAllocation, ServiceTemplate
from app.services.compose_import import import_compose
from app.services.catalog import BUILTIN_IDS, LATE_BUILTIN_IDS

router = APIRouter(prefix="/api/services", tags=["Services & Allocations"])


async def _is_builtin(service_id: str) -> bool:
    """True for a built-in service, unless it is an older custom service kept under a pack id."""
    if service_id not in BUILTIN_IDS:
        return False
    return not (service_id in LATE_BUILTIN_IDS and any(c.id == service_id for c in await get_custom_services()))


@router.get("", response_model=List[ServiceTemplate])
async def list_service_catalog():
    return await load_catalog()


@router.post("/custom", response_model=ServiceTemplate)
async def create_custom_service(template: ServiceTemplate):
    """Adds your own container to the catalog so it can be planned and deployed."""
    if template.id in BUILTIN_IDS:
        raise HTTPException(status_code=409, detail=f"'{template.id}' is a built-in service id")
    if any(s.id == template.id for s in await load_catalog()):
        raise HTTPException(status_code=409, detail=f"Service '{template.id}' already exists")
    return await save_custom_service(template)


@router.post("/import-compose", response_model=ComposeImportResult)
async def import_compose_file(payload: ComposeImportRequest):
    """Drafts of custom services from a docker-compose file (pasted or linked). Nothing is saved:
    the dashboard shows them for review and saves the ones you keep through POST /custom."""
    existing = {s.id for s in await load_catalog()}
    return await import_compose(payload.yaml, payload.url, existing)


@router.put("/custom/{service_id}", response_model=ServiceTemplate)
async def update_custom_service(service_id: str, template: ServiceTemplate):
    if await _is_builtin(service_id):
        raise HTTPException(status_code=400, detail="Built-in services cannot be edited")
    if template.id != service_id:
        raise HTTPException(status_code=400, detail="Service id cannot be changed")
    return await save_custom_service(template)


@router.delete("/custom/{service_id}")
async def remove_custom_service(service_id: str):
    if await _is_builtin(service_id):
        raise HTTPException(status_code=400, detail="Built-in services cannot be deleted")
    if not await delete_custom_service(service_id):
        raise HTTPException(status_code=404, detail="Custom service not found")
    return {"message": f"Deleted {service_id}"}


@router.get("/allocations", response_model=List[ServiceAllocation])
async def list_allocations():
    return await get_all_allocations(await load_catalog())


async def _validate_allocation(alloc: ServiceAllocation, catalog_ids: set, node_ids: set) -> None:
    if alloc.service_id not in catalog_ids:
        raise HTTPException(status_code=404, detail=f"Unknown service '{alloc.service_id}'")
    if alloc.node_id is not None and alloc.node_id not in node_ids:
        raise HTTPException(status_code=404, detail=f"Unknown node '{alloc.node_id}'")


@router.post("/allocations", response_model=ServiceAllocation)
async def update_allocation(alloc: ServiceAllocation):
    catalog_ids = {s.id for s in await load_catalog()}
    node_ids = {n.id for n in await get_all_nodes()}
    await _validate_allocation(alloc, catalog_ids, node_ids)
    await save_allocation(alloc)
    return alloc


@router.post("/allocations/batch")
async def update_allocations_batch(allocations: List[ServiceAllocation]):
    catalog_ids = {s.id for s in await load_catalog()}
    node_ids = {n.id for n in await get_all_nodes()}
    for a in allocations:
        await _validate_allocation(a, catalog_ids, node_ids)
    for a in allocations:
        await save_allocation(a)
    return {"message": f"Updated {len(allocations)} allocations"}

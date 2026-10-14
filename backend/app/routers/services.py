from typing import List
from fastapi import APIRouter
from app.models import ServiceTemplate, ServiceAllocation
from app.services.catalog import get_default_catalog
from app.database import get_all_allocations, save_allocation

router = APIRouter(prefix="/api/services", tags=["Services & Allocations"])

@router.get("", response_model=List[ServiceTemplate])
async def list_service_catalog():
    return get_default_catalog()

@router.get("/allocations", response_model=List[ServiceAllocation])
async def list_allocations():
    return await get_all_allocations()

@router.post("/allocations", response_model=ServiceAllocation)
async def update_allocation(alloc: ServiceAllocation):
    await save_allocation(alloc)
    return alloc

@router.post("/allocations/batch")
async def update_allocations_batch(allocations: List[ServiceAllocation]):
    for a in allocations:
        await save_allocation(a)
    return {"message": f"Updated {len(allocations)} allocations"}

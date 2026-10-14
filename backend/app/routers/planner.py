from typing import List
from fastapi import APIRouter
from app.models import PlanValidation, PlanRecommendation, ServiceAllocation
from app.database import get_all_nodes, get_all_allocations, save_allocation
from app.services.catalog import get_default_catalog
from app.services.planner import validate_plan, auto_optimize_plan

router = APIRouter(prefix="/api/planner", tags=["Planner"])

@router.get("/validate", response_model=PlanValidation)
async def get_plan_validation():
    nodes = await get_all_nodes()
    allocations = await get_all_allocations()
    return validate_plan(nodes, allocations)

@router.post("/auto-optimize", response_model=List[PlanRecommendation])
async def get_auto_optimization():
    nodes = await get_all_nodes()
    catalog = get_default_catalog()
    return auto_optimize_plan(nodes, catalog)

@router.post("/apply-recommendations")
async def apply_recommendations(recs: List[PlanRecommendation]):
    current_allocs = {a.service_id: a for a in await get_all_allocations()}
    applied_count = 0
    
    for r in recs:
        if r.service_id in current_allocs:
            alloc = current_allocs[r.service_id]
            alloc.node_id = r.recommended_node_id
            alloc.enabled = True
            await save_allocation(alloc)
            applied_count += 1
        else:
            new_alloc = ServiceAllocation(
                service_id=r.service_id,
                node_id=r.recommended_node_id,
                enabled=True
            )
            await save_allocation(new_alloc)
            applied_count += 1
            
    return {"message": f"Applied {applied_count} recommendations successfully"}

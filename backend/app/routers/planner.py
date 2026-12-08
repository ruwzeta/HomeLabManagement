from typing import List

from fastapi import APIRouter, Query

from app.database import get_all_allocations, get_all_nodes, load_catalog, save_allocation
from app.models import AutoOptimizeResult, PlanRecommendation, PlanValidation, ServiceAllocation
from app.services.catalog import catalog_map
from app.services.placement import gather_context
from app.services.planner import optimize_placement, validate_plan

router = APIRouter(prefix="/api/planner", tags=["Planner"])


@router.get("/validate", response_model=PlanValidation)
async def get_plan_validation():
    nodes = await get_all_nodes()
    catalog = await load_catalog()
    allocations = await get_all_allocations()
    return validate_plan(nodes, allocations, catalog_map(catalog))


@router.post("/auto-optimize", response_model=AutoOptimizeResult)
async def get_auto_optimization(live: bool = Query(default=True, description="List running containers on each node")):
    """Recommends a node for every enabled service (or the default set when none are enabled),
    taking into account what already runs on each node."""
    nodes = await get_all_nodes()
    catalog = await load_catalog()
    allocations = await get_all_allocations()
    context = await gather_context(nodes, live=live)
    return optimize_placement(nodes, catalog, allocations, context)


@router.post("/apply-recommendations")
async def apply_recommendations(recs: List[PlanRecommendation]):
    current = {a.service_id: a for a in await get_all_allocations(await load_catalog())}
    node_ids = {n.id for n in await get_all_nodes()}
    applied = 0
    for r in recs:
        if r.recommended_node_id not in node_ids:
            continue
        alloc = current.get(r.service_id) or ServiceAllocation(service_id=r.service_id)
        alloc.node_id = r.recommended_node_id
        alloc.enabled = True
        await save_allocation(alloc)
        applied += 1
    return {"message": f"Applied {applied} recommendations successfully"}

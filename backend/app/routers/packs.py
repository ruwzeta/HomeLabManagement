from typing import List

from fastapi import APIRouter

from app.database import get_all_allocations, get_all_nodes, load_catalog, save_allocation
from app.models import PackInstallRequest, PackInstallResult, PackView
from app.services import packs
from app.services.catalog import catalog_map

router = APIRouter(prefix="/api/packs", tags=["Service packs"])


async def _state():
    catalog = catalog_map(await load_catalog())
    return catalog, await get_all_allocations(list(catalog.values()))


@router.get("", response_model=List[PackView])
async def list_packs():
    catalog, allocations = await _state()
    return [packs.pack_view(p, catalog, allocations) for p in packs.get_packs()]


@router.post("/{pack_id}/install", response_model=PackInstallResult)
async def install_pack(pack_id: str, payload: PackInstallRequest):
    """Puts every member of the pack on one node with the form's settings. Nothing starts until
    the node is deployed from the Deploy tab."""
    pack = packs.get_pack(pack_id)
    catalog, allocations = await _state()
    planned, warnings = packs.plan_install(pack, payload, catalog, allocations, await get_all_nodes())
    for a in planned:
        await save_allocation(a)
    catalog, allocations = await _state()
    return PackInstallResult(pack=packs.pack_view(pack, catalog, allocations), allocations=planned,
                             warnings=warnings)


@router.post("/{pack_id}/remove", response_model=PackView)
async def remove_pack(pack_id: str):
    """Turns the pack's services off. Their data folders stay on the node; the containers stop at
    the next deploy."""
    pack = packs.get_pack(pack_id)
    catalog, allocations = await _state()
    for a in packs.plan_remove(pack, catalog, allocations):
        await save_allocation(a)
    catalog, allocations = await _state()
    return packs.pack_view(pack, catalog, allocations)

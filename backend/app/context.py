from fastapi import HTTPException

from app.database import (
    get_all_allocations,
    get_all_nodes,
    get_node_by_id,
    get_or_create_secrets,
    load_catalog,
)
from app.models import Node
from app.services.catalog import catalog_map
from app.services.compose_gen import RenderContext, collect_secret_names


async def build_render_context() -> RenderContext:
    nodes = await get_all_nodes()
    catalog = catalog_map(await load_catalog())
    allocations = await get_all_allocations()
    secrets = await get_or_create_secrets(collect_secret_names(catalog, allocations))
    return RenderContext(nodes=nodes, allocations=allocations, catalog=catalog, secrets=secrets)


async def require_node(node_id: str) -> Node:
    node = await get_node_by_id(node_id)
    if not node:
        raise HTTPException(status_code=404, detail="Node not found")
    return node

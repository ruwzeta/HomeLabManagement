from typing import Dict, List

from fastapi import APIRouter

from app.config import settings
from app.models import AdoptRequest, CredentialInput, ServiceHubView, UnmanagedContainer, WidgetValue
from app.services import adopt as adopt_service, connectors

router = APIRouter(prefix="/api/connectors", tags=["Service Hub"])


@router.get("", response_model=ServiceHubView)
async def hub():
    return await connectors.hub_view(settings.connector_checks)


@router.post("/check", response_model=ServiceHubView)
async def check_now():
    """Runs every health check now instead of waiting for the next minute."""
    await connectors.check_all()
    return await connectors.hub_view(settings.connector_checks)


@router.get("/unmanaged")
async def list_unmanaged() -> Dict[str, object]:
    containers, failed = await adopt_service.unmanaged()
    return {"containers": [c.model_dump() for c in containers], "unreachable": failed}


@router.post("/adopt")
async def adopt(payload: AdoptRequest):
    service_id, message = await adopt_service.adopt(payload)
    return {"service_id": service_id, "message": message}


@router.get("/{service_id}/widgets", response_model=List[WidgetValue])
async def widgets(service_id: str):
    return await connectors.widgets(await connectors.target(service_id))


@router.post("/{service_id}/actions/{action_id}")
async def run_action(service_id: str, action_id: str):
    return {"message": await connectors.run_action(await connectors.target(service_id), action_id)}


@router.put("/{service_id}/credential")
async def save_credential(service_id: str, payload: CredentialInput):
    await connectors.save_pasted_key(await connectors.target(service_id), payload.value)
    return {"message": "Saved."}


@router.post("/{service_id}/release")
async def release(service_id: str):
    return {"message": await adopt_service.release(service_id)}

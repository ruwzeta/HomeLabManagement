from typing import Optional

from fastapi import APIRouter
from fastapi.responses import Response

from app.models import AccessConfig, AccessConfigUpdate, AccessView, DnsPlan, ExposureReport
from app.services import access, exposure

router = APIRouter(prefix="/api/access", tags=["Access"])


@router.get("", response_model=AccessView)
async def get_access():
    return await access.view()


@router.put("/config", response_model=AccessConfig)
async def update_config(payload: AccessConfigUpdate):
    return await access.save_config(payload)


@router.post("/apply")
async def apply_names():
    return {"message": await access.apply()}


@router.get("/root-certificate")
async def root_certificate():
    pem = await access.root_certificate()
    return Response(pem, media_type="application/x-x509-ca-cert",
                    headers={"Content-Disposition": 'attachment; filename="homeorch-caddy-root.crt"'})


@router.get("/dns", response_model=DnsPlan)
async def dns_plan():
    return await access.dns_plan()


@router.post("/dns/apply", response_model=DnsPlan)
async def dns_apply():
    return await access.dns_apply()


@router.get("/exposure", response_model=Optional[ExposureReport])
async def last_audit():
    return await exposure.last()


@router.post("/exposure", response_model=ExposureReport)
async def run_audit(router_check: bool = True):
    return await exposure.audit(check_router=router_check)

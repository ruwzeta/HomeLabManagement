from typing import List, Literal

from fastapi import APIRouter, HTTPException, Query

from app.config import settings
from app.database import list_digests
from app.models import (
    DataHealthOverview, DataHealthSettings, DataHealthSettingsPublic, DataHealthTrends, Digest, HAEntityOption,
    SourceSeries,
)
from app.services import datahealth
from app.services import homeassistant as ha
from app.services.insights import get_alert_settings

router = APIRouter(prefix="/api/datahealth", tags=["Data Health"])


@router.get("/overview", response_model=DataHealthOverview)
async def get_overview():
    """The latest quality check results (re-run every 5 minutes by the sampler)."""
    return await datahealth.overview(settings.metrics_sampler)


@router.post("/refresh", response_model=DataHealthOverview)
async def refresh():
    return await datahealth.evaluate(alert_cfg=await get_alert_settings(), sampling=settings.metrics_sampler)


@router.get("/series", response_model=SourceSeries)
async def get_series(source: str = Query(min_length=3, max_length=300),
                     range: Literal["24h", "7d", "30d"] = Query(default="24h")):
    if source.split(":", 1)[0] not in ("node", "container", "sensor"):
        raise HTTPException(status_code=400, detail="Charts exist for nodes, containers and sensors")
    return await datahealth.source_series(source, range)


@router.get("/trends", response_model=DataHealthTrends)
async def get_trends():
    return await datahealth.trends()


@router.get("/settings", response_model=DataHealthSettingsPublic)
async def get_settings():
    return await datahealth.public_settings()


@router.put("/settings", response_model=DataHealthSettingsPublic)
async def put_settings(cfg: DataHealthSettings):
    """llm.api_key: leave out (null) to keep the stored key, send "" to remove it."""
    return await datahealth.save_settings(cfg)


@router.get("/ha-entities", response_model=List[HAEntityOption])
async def get_ha_entities():
    try:
        return await datahealth.ha_entities()
    except ha.HomeAssistantError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail)


@router.get("/digests", response_model=List[Digest])
async def get_digests(limit: int = Query(default=12, ge=1, le=60)):
    return await list_digests(limit)


@router.post("/digests", response_model=Digest)
async def create_digest(send: bool = Query(default=False)):
    """Builds a digest of the last 7 days now (and sends it to Home Assistant when send=true)."""
    return await datahealth.build_digest(send=send)

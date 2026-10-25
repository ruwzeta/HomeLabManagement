from typing import List

from fastapi import APIRouter, HTTPException, Query

from app.config import settings
from app.database import get_node_by_id, list_alerts
from app.models import AlertEvent, AlertSettings, ContainerMetricSeries, InsightsSummary, MetricRange, NodeMetricSeries
from app.services import insights

router = APIRouter(prefix="/api/insights", tags=["Insights"])


async def _require_node(node_id: str) -> None:
    if not await get_node_by_id(node_id):
        raise HTTPException(status_code=404, detail="Node not found")


@router.get("/summary", response_model=InsightsSummary)
async def get_summary(days: int = Query(default=30, ge=1, le=90)):
    return await insights.summary(days, settings.metrics_sampler)


@router.get("/nodes/{node_id}/metrics", response_model=NodeMetricSeries)
async def node_metrics(node_id: str, range: MetricRange = Query(default="24h")):
    await _require_node(node_id)
    return await insights.node_history(node_id, range)


@router.get("/nodes/{node_id}/containers", response_model=List[ContainerMetricSeries])
async def container_metrics(node_id: str, range: MetricRange = Query(default="24h"),
                            limit: int = Query(default=12, ge=1, le=50)):
    await _require_node(node_id)
    return await insights.container_history(node_id, range, limit=limit)


@router.get("/alerts", response_model=List[AlertEvent])
async def get_alerts(limit: int = Query(default=50, ge=1, le=500)):
    """Open alerts first, then recently resolved ones."""
    return await list_alerts(limit)


@router.get("/alert-settings", response_model=AlertSettings)
async def get_alert_settings():
    return await insights.get_alert_settings()


@router.put("/alert-settings", response_model=AlertSettings)
async def put_alert_settings(cfg: AlertSettings):
    return await insights.save_alert_settings(cfg)

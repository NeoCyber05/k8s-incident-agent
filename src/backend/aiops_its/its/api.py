"""Read-only ITS endpoints: field topology (for the map) and incident blast radius."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from aiops_its.its.incident_views import (
    IncidentNotFoundError,
    IncidentStatusFilter,
    IncidentWithoutTopologyError,
    get_incident_topology,
    list_topology_incidents,
)
from aiops_its.platform_kernel.config import settings
from aiops_its.platform_kernel.database import get_db_session
from aiops_its.platform_kernel.observability import get_logger

logger = get_logger("aiops_its.its.api")

its_router = APIRouter(prefix="/api/v1/its", tags=["its"])


def _require_enabled() -> None:
    if not settings.ITS_MODULE_ENABLED:
        raise HTTPException(status_code=404, detail="ITS module is disabled")


@its_router.get("/topology")
async def get_topology() -> dict[str, Any]:
    _require_enabled()
    from aiops_its.its.topology import load_configured_topology

    topology = load_configured_topology()
    return {"nodes": [node.as_public_dict() for node in topology.nodes()]}


@its_router.get("/state")
async def get_field_state() -> dict[str, Any]:
    """Live health of every topology node, derived from the collector metrics."""
    _require_enabled()
    import asyncio
    from datetime import datetime, timezone

    from aiops_its.its.health import FieldTrends, query_trends, score_node
    from aiops_its.its.live import query_live_state
    from aiops_its.its.topology import load_configured_topology

    topology = load_configured_topology()
    observed_at = datetime.now(timezone.utc).isoformat()
    live_result, trends_result = await asyncio.gather(
        query_live_state(settings.PROMETHEUS_URL),
        query_trends(settings.PROMETHEUS_URL),
        return_exceptions=True,
    )
    if isinstance(live_result, BaseException):
        logger.warning(f"ITS live state unavailable: {live_result}")
        return {"observed_at": observed_at, "available": False, "nodes": {}}
    live = live_result
    # Trends only refine the score; a failure there keeps the live map working.
    trends = trends_result if isinstance(trends_result, FieldTrends) else FieldTrends({})
    nodes: dict[str, Any] = {}
    for node in topology.nodes():
        if node.kind == "site":
            continue
        health, reasons = live.health(topology, node.id)
        nodes[node.id] = {
            "health": health,
            "reasons": reasons,
            "metrics": live.samples.get(node.id, {}),
            **score_node(topology, live, trends, node.id).as_dict(),
        }
    return {"observed_at": observed_at, "available": True, "nodes": nodes}


@its_router.get("/incidents")
async def list_its_incidents(
    status: IncidentStatusFilter | None = Query(None),
    limit: int = Query(20, ge=1, le=100),
    db: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    """Topology-correlated incidents, newest first (map overlay and acceptance checks)."""
    _require_enabled()
    return {"incidents": await list_topology_incidents(db, status=status, limit=limit)}


@its_router.get("/incidents/{incident_id}/blast-radius")
async def get_incident_blast_radius(
    incident_id: str,
    db: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    _require_enabled()
    try:
        return await get_incident_topology(db, incident_id)
    except IncidentNotFoundError:
        raise HTTPException(status_code=404, detail="incident not found") from None
    except IncidentWithoutTopologyError:
        raise HTTPException(status_code=404, detail="incident has no ITS topology context") from None

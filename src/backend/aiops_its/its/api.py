"""Read-only ITS endpoints: field topology (for the map) and incident blast radius."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pymongo.asynchronous.database import AsyncDatabase
from fastapi import Request
from aiops_its.platform_kernel.mongo import get_mongo_database

def get_db(request: Request) -> AsyncDatabase:
    if get_mongo_database in request.app.dependency_overrides:
        return request.app.dependency_overrides[get_mongo_database]()
    if getattr(request.app.state, "mongo_db", None) is not None:
        return request.app.state.mongo_db
    return get_mongo_database()

get_db_session = get_db
AsyncSession = Any

from aiops_its.its.incident_views import (
    IncidentNotFoundError,
    IncidentStatusFilter,
    IncidentWithoutTopologyError,
    get_incident_topology,
    list_topology_incidents,
)
from aiops_its.platform_kernel.config import settings
from aiops_its.platform_kernel.observability import get_logger

logger = get_logger("aiops_its.its.api")

its_router = APIRouter(prefix="/api/v1/its", tags=["its"])


def _require_enabled() -> None:
    if not settings.ITS_MODULE_ENABLED:
        raise HTTPException(status_code=404, detail="ITS module is disabled")


@its_router.get("/topology")
async def get_topology() -> dict[str, Any]:
    _require_enabled()
    from aiops_its.its.topology import get_configured_topology

    topology = await get_configured_topology()
    return {"nodes": [node.as_public_dict() for node in topology.nodes()]}


@its_router.get("/state")
async def get_field_state() -> dict[str, Any]:
    """Live health of every topology node, derived from the collector metrics."""
    _require_enabled()
    import asyncio
    from datetime import datetime, timezone

    from aiops_its.its.health import FieldTrends, query_trends, score_node
    from aiops_its.its.live import query_live_state
    from aiops_its.its.topology import get_configured_topology

    topology = await get_configured_topology()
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


@its_router.get("/nodes/{node_id}/assessment")
async def get_node_assessment(node_id: str) -> dict[str, Any]:
    """The agent's topology verdict for one node: Patient-0, healthy upstream, blast radius.

    Runs the same ``locate_its_upstream_failure`` tool the incident and chat
    agents call, so the map shows exactly what the agent concluded.
    """
    _require_enabled()
    from aiops_its.agent.tools.its import LocateItsUpstreamFailureTool
    from aiops_its.its.topology import get_configured_topology

    topology = await get_configured_topology()
    if node_id not in topology or topology.node(node_id).kind == "site":
        raise HTTPException(status_code=404, detail="unknown ITS field node")
    result = await LocateItsUpstreamFailureTool(topology=topology).safe_execute(node_id=node_id)
    data = dict(result.data or {})
    data.pop("excerpt", None)
    return {
        "node_id": node_id,
        "available": result.status == "success",
        "summary": result.summary,
        "suspected_root": data.get("suspected_root"),
        "root_kind": data.get("root_kind"),
        "remote_remediation_applicable": bool(data.get("remote_remediation_applicable")),
        "healthy_upstream": data.get("healthy_upstream") or [],
        "recommended_action": data.get("recommended_action"),
        "blast_radius": data.get("blast_radius"),
    }


@its_router.get("/corridors")
async def get_corridors() -> dict[str, Any]:
    _require_enabled()
    from aiops_its.its.corridors import load_corridors
    from aiops_its.its.topology import get_configured_topology

    return {"corridors": load_corridors(await get_configured_topology())}


@its_router.get("/heatmap")
async def get_failure_heatmap(
    hours: int = Query(168, ge=1, le=24 * 30),
    db: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    """Alert frequency per node over the last ``hours`` (deduplicated alert records)."""
    _require_enabled()
    from aiops_its.its.heatmap import failure_heatmap
    from aiops_its.its.topology import get_configured_topology

    return await failure_heatmap(db, await get_configured_topology(), hours=hours)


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

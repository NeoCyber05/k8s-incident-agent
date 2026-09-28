"""Read-only ITS endpoints: field topology (for the map) and incident blast radius."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from aiops_its.chat_sessions.domain import IncidentStatus
from aiops_its.chat_sessions.persistence import IncidentCaseModel
from aiops_its.its.incidents import SNAPSHOT_KEY
from aiops_its.platform_kernel.config import settings
from aiops_its.platform_kernel.database import get_db_session
from aiops_its.platform_kernel.observability import get_logger
from aiops_its.rca.persistence import RcaRunModel

logger = get_logger("aiops_its.its.api")

its_router = APIRouter(prefix="/api/v1/its", tags=["its"])

_PUBLIC_ATTRIBUTES = ("model", "heading", "installed_at", "switch_port", "route", "power_feed", "kind", "provider")


def _require_enabled() -> None:
    if not settings.ITS_MODULE_ENABLED:
        raise HTTPException(status_code=404, detail="ITS module is disabled")


@its_router.get("/topology")
async def get_topology() -> dict[str, Any]:
    _require_enabled()
    from aiops_its.its.topology import load_configured_topology

    topology = load_configured_topology()
    nodes = []
    for node in topology.nodes():
        nodes.append(
            {
                "id": node.id,
                "kind": node.kind,
                "site": node.site_id,
                "parents": list(node.parents),
                "display_name": node.display_name,
                "device_type": node.device_type,
                "geo": {"lat": node.geo.lat, "lon": node.geo.lon} if node.geo else None,
                "attributes": {
                    key: str(node.attributes[key]) for key in _PUBLIC_ATTRIBUTES if key in node.attributes
                },
            }
        )
    return {"nodes": nodes}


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


async def _latest_analysis(db: AsyncSession, alert_id: str) -> dict[str, Any] | None:
    run = await db.scalar(
        select(RcaRunModel)
        .where(RcaRunModel.alert_id == alert_id)
        .order_by(RcaRunModel.analysis_version.desc())
        .limit(1)
    )
    if run is None:
        return None
    report = run.report
    top = (report.root_causes or [None])[0] if report is not None else None
    return {
        "run_id": run.id,
        "state": run.state,
        "summary": report.summary if report is not None else None,
        "top_cause": top.get("title") if isinstance(top, dict) else None,
        "confidence": top.get("confidence") if isinstance(top, dict) else None,
        "causal_chain": (top.get("causal_chain") or []) if isinstance(top, dict) else [],
    }


@its_router.get("/incidents")
async def list_its_incidents(
    status: str | None = Query(None, pattern="^(OPEN|RECOVERY_PENDING|CLOSED|ACTIVE)$"),
    limit: int = Query(20, ge=1, le=100),
    db: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    """Topology-correlated incidents, newest first (map overlay and acceptance checks)."""
    _require_enabled()
    stmt = (
        select(IncidentCaseModel)
        .where(IncidentCaseModel.correlation_key.like("topology:%"))
        .order_by(IncidentCaseModel.opened_at.desc())
        .limit(limit)
    )
    if status == "ACTIVE":
        stmt = stmt.where(
            IncidentCaseModel.status.in_((IncidentStatus.OPEN.value, IncidentStatus.RECOVERY_PENDING.value))
        )
    elif status:
        stmt = stmt.where(IncidentCaseModel.status == status)
    items = []
    for incident in (await db.scalars(stmt)).all():
        state = (incident.context_snapshot or {}).get(SNAPSHOT_KEY) or {}
        roles = state.get("roles") or {}
        items.append(
            {
                "incident_id": incident.id,
                "title": incident.title,
                "status": incident.status,
                "opened_at": incident.opened_at.isoformat() if incident.opened_at else None,
                "close_after": incident.close_after.isoformat() if incident.close_after else None,
                "sites": state.get("sites") or [],
                "root_nodes": state.get("root_nodes") or [],
                "roots": sorted(
                    f"{role.get('alert_name')}@{role.get('node_id')}"
                    for role in roles.values()
                    if role.get("role") == "root"
                ),
                "symptom_count": sum(1 for role in roles.values() if role.get("role") == "symptom"),
                "root_alerts": [
                    {
                        "alert_id": alert_id,
                        "alert_name": role.get("alert_name"),
                        "node_id": role.get("node_id"),
                        "analysis": await _latest_analysis(db, alert_id),
                    }
                    for alert_id, role in sorted(roles.items())
                    if role.get("role") == "root"
                ],
                "blast_radius": state.get("blast_radius"),
                "updated_at": state.get("updated_at"),
            }
        )
    return {"incidents": items}


@its_router.get("/incidents/{incident_id}/blast-radius")
async def get_incident_blast_radius(
    incident_id: str,
    db: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    _require_enabled()
    incident = await db.get(IncidentCaseModel, incident_id)
    if incident is None:
        raise HTTPException(status_code=404, detail="incident not found")
    state = (incident.context_snapshot or {}).get(SNAPSHOT_KEY)
    if not state:
        raise HTTPException(status_code=404, detail="incident has no ITS topology context")
    roles = state.get("roles") or {}
    return {
        "incident_id": incident.id,
        "status": incident.status,
        "sites": state.get("sites") or [],
        "root_nodes": state.get("root_nodes") or [],
        "blast_radius": state.get("blast_radius"),
        "alerts": [
            {"alert_id": alert_id, **{key: value for key, value in role.items() if key != "updated_at"}}
            for alert_id, role in sorted(roles.items())
        ],
        "updated_at": state.get("updated_at"),
    }

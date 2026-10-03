"""Read models for topology-correlated ITS incidents.

Shared by the REST API (live map overlay) and the agent tools so both report
the same roots, symptoms and blast radius for an incident.
"""

from __future__ import annotations

from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from aiops_its.chat_sessions.domain import IncidentStatus
from aiops_its.chat_sessions.persistence import IncidentCaseModel
from aiops_its.its.incidents import SNAPSHOT_KEY
from aiops_its.rca.persistence import RcaRunModel

IncidentStatusFilter = Literal["OPEN", "RECOVERY_PENDING", "CLOSED", "ACTIVE"]

_ACTIVE_STATUSES = (IncidentStatus.OPEN.value, IncidentStatus.RECOVERY_PENDING.value)
TOPOLOGY_CORRELATION_PREFIX = "topology:"


class IncidentNotFoundError(LookupError):
    """The incident ID does not exist."""


class IncidentWithoutTopologyError(LookupError):
    """The incident exists but was not correlated through the ITS topology."""


def _topology_state(incident: IncidentCaseModel) -> dict[str, Any]:
    return (incident.context_snapshot or {}).get(SNAPSHOT_KEY) or {}


def _is_predictive_name(alert_name: object) -> bool:
    """Predictive alert rules follow the "...Predicted" naming convention.

    Role dicts carry ``alert_name`` but not the raw Prometheus labels, so we
    cannot reuse the ``predictive`` label here; see ``its_rules.yml``.
    """
    return str(alert_name or "").endswith("Predicted")


async def latest_analysis(db: AsyncSession, alert_id: str) -> dict[str, Any] | None:
    """Summary of the newest RCA run for one alert, or ``None`` if never analysed."""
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


async def list_topology_incidents(
    db: AsyncSession,
    *,
    status: IncidentStatusFilter | None = None,
    limit: int = 20,
) -> list[dict[str, Any]]:
    """Topology-correlated incidents, newest first, with root alerts and their RCA."""
    stmt = (
        select(IncidentCaseModel)
        .where(IncidentCaseModel.correlation_key.like(f"{TOPOLOGY_CORRELATION_PREFIX}%"))
        .order_by(IncidentCaseModel.opened_at.desc())
        .limit(limit)
    )
    if status == "ACTIVE":
        stmt = stmt.where(IncidentCaseModel.status.in_(_ACTIVE_STATUSES))
    elif status:
        stmt = stmt.where(IncidentCaseModel.status == status)

    items = []
    for incident in (await db.scalars(stmt)).all():
        state = _topology_state(incident)
        roles = state.get("roles") or {}
        root_roles = sorted((alert_id, role) for alert_id, role in roles.items() if role.get("role") == "root")
        items.append(
            {
                "incident_id": incident.id,
                "title": incident.title,
                "status": incident.status,
                "opened_at": incident.opened_at.isoformat() if incident.opened_at else None,
                "close_after": incident.close_after.isoformat() if incident.close_after else None,
                "sites": state.get("sites") or [],
                "root_nodes": state.get("root_nodes") or [],
                "roots": sorted(f"{role.get('alert_name')}@{role.get('node_id')}" for _, role in root_roles),
                "symptom_count": sum(1 for role in roles.values() if role.get("role") == "symptom"),
                "root_alerts": [
                    {
                        "alert_id": alert_id,
                        "alert_name": role.get("alert_name"),
                        "node_id": role.get("node_id"),
                        "analysis": await latest_analysis(db, alert_id),
                        "predictive": _is_predictive_name(role.get("alert_name")),
                    }
                    for alert_id, role in root_roles
                ],
                "predictive": bool(root_roles)
                and all(_is_predictive_name(role.get("alert_name")) for _, role in root_roles),
                "blast_radius": state.get("blast_radius"),
                "updated_at": state.get("updated_at"),
            }
        )
    return items


async def get_incident_topology(db: AsyncSession, incident_id: str) -> dict[str, Any]:
    """Alert roles (root/symptom) and blast radius of one ITS incident."""
    incident = await db.get(IncidentCaseModel, incident_id)
    if incident is None:
        raise IncidentNotFoundError(incident_id)
    state = _topology_state(incident)
    if not state:
        raise IncidentWithoutTopologyError(incident_id)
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

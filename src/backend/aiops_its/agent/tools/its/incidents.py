"""Topology-correlated ITS incident tools."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field
AsyncSession = Any
async_sessionmaker = Any

from aiops_its.agent.tools.base import AgentTool, ToolResult
from aiops_its.agent.tools.its.base import StrictArgs
from aiops_its.platform_kernel.mongo import open_db
from aiops_its.its.incident_views import (
    IncidentNotFoundError,
    IncidentWithoutTopologyError,
    get_incident_topology,
    list_topology_incidents,
)


class ListItsIncidentsArgs(StrictArgs):
    status: Literal["ACTIVE", "OPEN", "RECOVERY_PENDING", "CLOSED"] = Field(
        default="ACTIVE",
        description="ACTIVE covers OPEN and RECOVERY_PENDING incidents.",
    )
    limit: int = Field(default=10, ge=1, le=50)


class InspectItsIncidentArgs(StrictArgs):
    incident_id: str = Field(min_length=1, max_length=64)


class _ItsIncidentTool(AgentTool):
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self.session_factory = session_factory


class ListItsIncidentsTool(_ItsIncidentTool):
    name = "list_its_incidents"
    description = (
        "List topology-correlated ITS incidents, newest first, with their root alerts (and latest RCA), "
        "number of suppressed symptom alerts and blast radius."
    )
    args_schema = ListItsIncidentsArgs

    async def execute(self, **kwargs: Any) -> ToolResult:
        async with open_db(self.session_factory) as db:
            incidents = await list_topology_incidents(db, status=kwargs["status"], limit=kwargs["limit"])
        if not incidents:
            return ToolResult(status="empty", summary=f"No {kwargs['status']} ITS incidents.", data={"incidents": []})
        return ToolResult(
            status="success",
            summary=f"Found {len(incidents)} {kwargs['status']} ITS incident(s).",
            data={"incidents": incidents},
        )


class InspectItsIncidentTool(_ItsIncidentTool):
    name = "inspect_its_incident"
    description = (
        "Show every alert in an ITS incident with its topology role: 'root' (the failing dependency) or "
        "'symptom' (a downstream effect whose notifications are suppressed), plus the blast radius."
    )
    args_schema = InspectItsIncidentArgs

    async def execute(self, **kwargs: Any) -> ToolResult:
        incident_id: str = kwargs["incident_id"]
        try:
            async with open_db(self.session_factory) as db:
                view = await get_incident_topology(db, incident_id)
        except IncidentNotFoundError:
            return ToolResult(status="error", summary=f"Incident {incident_id} not found.", error="IncidentNotFound")
        except IncidentWithoutTopologyError:
            return ToolResult(
                status="error",
                summary=f"Incident {incident_id} is not an ITS topology incident.",
                error="NotAnItsIncident",
            )
        roots = [alert["node_id"] for alert in view["alerts"] if alert.get("role") == "root"]
        return ToolResult(
            status="success",
            summary=f"Incident {incident_id} ({view['status']}) has {len(view['alerts'])} alert(s); "
            f"root node(s): {', '.join(roots) or 'none'}.",
            data=view,
        )

"""Agent tools for the ITS field-device module.

Read tools expose the field topology, live and historical device state,
collector events and topology-correlated incidents. Root-cause and impact
facts (most upstream failure, blast radius) are computed deterministically
from ``config/its_topology.yaml`` and the collector metrics, never inferred
by the model. Write tools only create approval requests.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aiops_its.agent.tools.base import AgentTool
from aiops_its.agent.tools.its.field_state import InspectItsFieldStateTool, LocateItsUpstreamFailureTool
from aiops_its.agent.tools.its.history import QueryItsDeviceEventsTool, QueryItsMetricHistoryTool
from aiops_its.agent.tools.its.incidents import InspectItsIncidentTool, ListItsIncidentsTool
from aiops_its.agent.tools.its.proposals import ProposeItsPoeResetTool, ProposeItsRebootTool, ProposeItsWorkOrderTool
from aiops_its.agent.tools.its.topology import ComputeItsBlastRadiusTool, InspectItsTopologyTool


def build_its_read_tools(
    session_factory: async_sessionmaker[AsyncSession] | None = None,
) -> list[AgentTool]:
    tools: list[AgentTool] = [
        InspectItsTopologyTool(),
        InspectItsFieldStateTool(),
        LocateItsUpstreamFailureTool(),
        ComputeItsBlastRadiusTool(),
        QueryItsMetricHistoryTool(),
        QueryItsDeviceEventsTool(),
    ]
    if session_factory is not None:
        tools += [ListItsIncidentsTool(session_factory), InspectItsIncidentTool(session_factory)]
    return tools


def build_its_action_tools(action_service: Any) -> list[AgentTool]:
    return [
        ProposeItsPoeResetTool(action_service),
        ProposeItsRebootTool(action_service),
        ProposeItsWorkOrderTool(action_service),
    ]


__all__ = [
    "ComputeItsBlastRadiusTool",
    "InspectItsFieldStateTool",
    "InspectItsIncidentTool",
    "InspectItsTopologyTool",
    "ListItsIncidentsTool",
    "LocateItsUpstreamFailureTool",
    "ProposeItsPoeResetTool",
    "ProposeItsRebootTool",
    "ProposeItsWorkOrderTool",
    "QueryItsDeviceEventsTool",
    "QueryItsMetricHistoryTool",
    "build_its_action_tools",
    "build_its_read_tools",
]

"""Standardized Tools Layer for aiops-its AI Agent.

Adheres to DEVOPS_AI_AGENT_SYNTHESIS design:
- QueryPrometheusTool
- QueryLokiTool
- SearchRunbooksTool
"""

from __future__ import annotations

from typing import Any, Optional
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aiops_its.agent.tools.base import AgentTool, ToolRegistry, ToolResult
from aiops_its.agent.tools.prometheus import QueryPrometheusArgs, QueryPrometheusTool
from aiops_its.agent.tools.loki import QueryLokiArgs, QueryLokiTool
from aiops_its.agent.tools.runbooks import SearchRunbooksArgs, SearchRunbooksTool
from aiops_its.agent.tools.lab_runs import InspectLabRunsArgs, InspectLabRunsTool
from aiops_its.agent.tools.kubernetes import (
    InspectKubernetesEventsArgs,
    InspectKubernetesEventsTool,
    InspectKubernetesServiceArgs,
    InspectKubernetesServiceTool,
    InspectKubernetesWorkloadsArgs,
    InspectKubernetesWorkloadsTool,
)
from aiops_its.agent.tools.alerts import InspectActiveAlertsArgs, InspectActiveAlertsTool
from aiops_its.agent.tools.traces import QueryTracesArgs, QueryTracesTool
from aiops_its.agent.tools.actions import ProposeScaleWorkloadTool, build_action_proposal_tools


def build_default_tool_registry(
    prom_client: Optional[Any] = None,
    loki_client: Optional[Any] = None,
    runbooks_dir: Optional[Path] = None,
    session_factory: async_sessionmaker[AsyncSession] | None = None,
    runner_client: Optional[Any] = None,
    alert_client: Optional[Any] = None,
    trace_client: Optional[Any] = None,
    action_service: Optional[Any] = None,
) -> ToolRegistry:
    """Instantiate and register all operational tools."""
    registry = ToolRegistry()
    registry.register(QueryPrometheusTool(prom_client=prom_client))
    registry.register(QueryLokiTool(loki_client=loki_client))
    registry.register(SearchRunbooksTool(runbooks_dir=runbooks_dir))
    if session_factory is not None:
        registry.register(InspectLabRunsTool(session_factory))
    if runner_client is not None:
        registry.register(InspectKubernetesWorkloadsTool(runner_client))
        registry.register(InspectKubernetesEventsTool(runner_client))
        registry.register(InspectKubernetesServiceTool(runner_client))
    if alert_client is not None:
        registry.register(InspectActiveAlertsTool(alert_client))
    if trace_client is not None:
        registry.register(QueryTracesTool(trace_client))
    if action_service is not None:
        for tool in build_action_proposal_tools(action_service):
            registry.register(tool)
    return registry


__all__ = [
    "AgentTool",
    "ToolResult",
    "ToolRegistry",
    "QueryPrometheusTool",
    "QueryPrometheusArgs",
    "QueryLokiTool",
    "QueryLokiArgs",
    "SearchRunbooksTool",
    "SearchRunbooksArgs",
    "InspectLabRunsTool",
    "InspectLabRunsArgs",
    "InspectKubernetesWorkloadsTool",
    "InspectKubernetesWorkloadsArgs",
    "InspectKubernetesEventsTool",
    "InspectKubernetesEventsArgs",
    "InspectKubernetesServiceTool",
    "InspectKubernetesServiceArgs",
    "InspectActiveAlertsTool",
    "InspectActiveAlertsArgs",
    "QueryTracesTool",
    "QueryTracesArgs",
    "ProposeScaleWorkloadTool",
    "build_action_proposal_tools",
    "build_default_tool_registry",
]

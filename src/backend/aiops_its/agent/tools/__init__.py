"""Standardized Tools Layer for AIOps-ITS AI Agent.

Adheres to DEVOPS_AI_AGENT_SYNTHESIS design:
- QueryPrometheusTool
- QueryLokiTool
- SearchRunbooksTool
- Target-scoped Telemetry Tools (QueryTargetMetricsTool, QueryTargetLogsTool, QueryTargetTracesTool)
- Operational Target Tools (ListOperationalTargetsTool, InspectTargetHealthTool)
- ITS field-device tools (topology, live field state, incidents, device action proposals)
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aiops_its.agent.tools.actions import ProposeScaleWorkloadTool, build_action_proposal_tools
from aiops_its.agent.tools.alerts import InspectActiveAlertsArgs, InspectActiveAlertsTool
from aiops_its.agent.tools.base import AgentTool, ToolRegistry, ToolResult
from aiops_its.agent.tools.its import build_its_action_tools, build_its_read_tools
from aiops_its.agent.tools.kubernetes import (
    InspectKubernetesEventsArgs,
    InspectKubernetesEventsTool,
    InspectKubernetesServiceArgs,
    InspectKubernetesServiceTool,
    InspectKubernetesWorkloadsArgs,
    InspectKubernetesWorkloadsTool,
)
from aiops_its.agent.tools.lab_runs import InspectLabRunsArgs, InspectLabRunsTool
from aiops_its.agent.tools.loki import QueryLokiArgs, QueryLokiTool
from aiops_its.agent.tools.prometheus import QueryPrometheusArgs, QueryPrometheusTool
from aiops_its.agent.tools.runbooks import SearchRunbooksArgs, SearchRunbooksTool
from aiops_its.agent.tools.target_telemetry import (
    QueryTargetLogsArgs,
    QueryTargetLogsTool,
    QueryTargetMetricsArgs,
    QueryTargetMetricsTool,
    QueryTargetTracesArgs,
    QueryTargetTracesTool,
)
from aiops_its.agent.tools.targets import (
    InspectTargetHealthArgs,
    InspectTargetHealthTool,
    ListOperationalTargetsArgs,
    ListOperationalTargetsTool,
)
from aiops_its.agent.tools.traces import QueryTracesArgs, QueryTracesTool
from aiops_its.platform_kernel.config import settings
from aiops_its.targets.models import OperationalTargetContext
from aiops_its.targets.resolver import OperationalTargetResolver


def build_default_tool_registry(
    prom_client: Optional[Any] = None,
    loki_client: Optional[Any] = None,
    runbooks_dir: Optional[Path] = None,
    session_factory: async_sessionmaker[AsyncSession] | None = None,
    runner_client: Optional[Any] = None,
    alert_client: Optional[Any] = None,
    trace_client: Optional[Any] = None,
    action_service: Optional[Any] = None,
    target_context: Optional[OperationalTargetContext] = None,
    target_resolver: Optional[OperationalTargetResolver] = None,
) -> ToolRegistry:
    """Instantiate and register operational tools, optionally scoped to a target context."""
    registry = ToolRegistry()
    if target_context is not None or target_resolver is not None:
        registry.register(ListOperationalTargetsTool(resolver=target_resolver))
        registry.register(InspectTargetHealthTool(resolver=target_resolver, target_context=target_context))

    if target_context is not None:
        registry.register(QueryTargetMetricsTool(context=target_context))
        registry.register(QueryTargetLogsTool(context=target_context))
        registry.register(QueryTargetTracesTool(context=target_context))
    else:
        registry.register(QueryPrometheusTool(prom_client=prom_client))
        registry.register(QueryLokiTool(loki_client=loki_client))
        if trace_client is not None:
            registry.register(QueryTracesTool(trace_client))

    registry.register(SearchRunbooksTool(runbooks_dir=runbooks_dir))
    if session_factory is not None:
        registry.register(InspectLabRunsTool(session_factory))
    if runner_client is not None:
        registry.register(
            InspectKubernetesWorkloadsTool(
                runner_client,
                context=target_context,
                cluster=target_context.cluster if target_context else "kind-kind",
                namespace=target_context.namespace if target_context else "default",
            )
        )
        registry.register(
            InspectKubernetesEventsTool(
                runner_client,
                context=target_context,
                cluster=target_context.cluster if target_context else "kind-kind",
                namespace=target_context.namespace if target_context else "default",
            )
        )
        registry.register(
            InspectKubernetesServiceTool(
                runner_client,
                context=target_context,
                cluster=target_context.cluster if target_context else "kind-kind",
                namespace=target_context.namespace if target_context else "default",
            )
        )
    if alert_client is not None:
        registry.register(InspectActiveAlertsTool(alert_client))

    if action_service is not None:
        for tool in build_action_proposal_tools(action_service, context=target_context):
            registry.register(tool)

    # ITS field devices are not an operational target, so a target-scoped
    # registry never sees them.
    if settings.ITS_MODULE_ENABLED and target_context is None:
        for tool in build_its_read_tools(session_factory):
            registry.register(tool)
        if action_service is not None:
            for tool in build_its_action_tools(action_service):
                registry.register(tool)
    return registry


def build_target_tool_registry(
    context: OperationalTargetContext,
    *,
    session_factory: async_sessionmaker[AsyncSession] | None = None,
    runner_client: Optional[Any] = None,
    alert_client: Optional[Any] = None,
    action_service: Optional[Any] = None,
    runbooks_dir: Optional[Path] = None,
    target_resolver: Optional[OperationalTargetResolver] = None,
) -> ToolRegistry:
    """Build a tool registry strictly bounded to the given operational target context."""
    return build_default_tool_registry(
        target_context=context,
        target_resolver=target_resolver,
        session_factory=session_factory,
        runner_client=runner_client,
        alert_client=alert_client,
        action_service=action_service,
        runbooks_dir=runbooks_dir,
    )


def build_system_tool_registry(
    *,
    session_factory: async_sessionmaker[AsyncSession] | None = None,
    target_resolver: Optional[OperationalTargetResolver] = None,
    runbooks_dir: Optional[Path] = None,
    alert_client: Optional[Any] = None,
    action_service: Optional[Any] = None,
) -> ToolRegistry:
    """Build a tool registry for system-scoped chat without deep target metrics/logs/actions.

    ITS field tools are the exception: field devices are not operational
    targets, so they are only reachable from system scope, including their
    approval-gated action proposals.
    """
    registry = ToolRegistry()
    if target_resolver is not None:
        registry.register(ListOperationalTargetsTool(resolver=target_resolver))
        registry.register(InspectTargetHealthTool(resolver=target_resolver))
    registry.register(SearchRunbooksTool(runbooks_dir=runbooks_dir))
    if session_factory is not None:
        registry.register(InspectLabRunsTool(session_factory))
    if alert_client is not None:
        registry.register(InspectActiveAlertsTool(alert_client))
    if settings.ITS_MODULE_ENABLED:
        for tool in build_its_read_tools(session_factory):
            registry.register(tool)
        if action_service is not None:
            for tool in build_its_action_tools(action_service):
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
    "QueryTargetMetricsTool",
    "QueryTargetMetricsArgs",
    "QueryTargetLogsTool",
    "QueryTargetLogsArgs",
    "QueryTargetTracesTool",
    "QueryTargetTracesArgs",
    "ListOperationalTargetsTool",
    "ListOperationalTargetsArgs",
    "InspectTargetHealthTool",
    "InspectTargetHealthArgs",
    "ProposeScaleWorkloadTool",
    "build_action_proposal_tools",
    "build_its_read_tools",
    "build_its_action_tools",
    "build_default_tool_registry",
    "build_target_tool_registry",
    "build_system_tool_registry",
]

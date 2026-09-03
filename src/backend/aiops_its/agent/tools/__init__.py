"""Standardized Tools Layer for aiops-its AI Agent.

Adheres to DEVOPS_AI_AGENT_SYNTHESIS design:
- QueryPrometheusTool
- QueryLokiTool
- SearchRunbooksTool
"""

from __future__ import annotations

from typing import Optional
from pathlib import Path

from aiops_its.agent.tools.base import AgentTool, ToolRegistry, ToolResult
from aiops_its.agent.tools.prometheus import QueryPrometheusArgs, QueryPrometheusTool
from aiops_its.agent.tools.loki import QueryLokiArgs, QueryLokiTool
from aiops_its.agent.tools.runbooks import SearchRunbooksArgs, SearchRunbooksTool


def build_default_tool_registry(
    prom_client: Optional[Any] = None,
    loki_client: Optional[Any] = None,
    runbooks_dir: Optional[Path] = None,
) -> ToolRegistry:
    """Instantiate and register all operational tools."""
    registry = ToolRegistry()
    registry.register(QueryPrometheusTool(prom_client=prom_client))
    registry.register(QueryLokiTool(loki_client=loki_client))
    registry.register(SearchRunbooksTool(runbooks_dir=runbooks_dir))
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
    "build_default_tool_registry",
]

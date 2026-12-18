"""Bounded trace search tool."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from k8s_incident_agent.actions.executors.base import redact_executor_output
from k8s_incident_agent.agent.tools.base import AgentTool, ToolResult


class QueryTracesArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    service: str = Field(min_length=1, max_length=128)
    duration_minutes: int = Field(default=15, ge=1, le=1440)
    limit: int = Field(default=20, ge=1, le=100)


class QueryTracesTool(AgentTool):
    name = "query_traces"
    description = (
        "Search recent traces for a service. Returns bounded trace identifiers and durations."
    )
    args_schema = QueryTracesArgs

    def __init__(self, trace_client: Any) -> None:
        self.trace_client = trace_client

    async def execute(self, **kwargs: Any) -> ToolResult:
        payload = await self.trace_client.search(**kwargs)
        items = list((payload or {}).get("items") or payload or [])
        items = [redact_executor_output(item) for item in items][: int(kwargs.get("limit") or 20)]
        for item in items:
            if isinstance(item, dict):
                item.pop("environment", None)
                item.pop("execution_mode", None)
        return ToolResult(
            status="success" if items else "empty",
            summary=f"Found {len(items)} trace(s) for {kwargs['service']}.",
            data={"items": items, "service": kwargs["service"]},
        )

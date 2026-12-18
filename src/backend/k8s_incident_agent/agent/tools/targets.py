"""Tools for inspecting operational targets and their fleet health."""

from __future__ import annotations

from typing import Any
from pydantic import BaseModel, ConfigDict, Field

from k8s_incident_agent.agent.tools.base import AgentTool, ToolResult
from k8s_incident_agent.targets.models import OperationalTargetContext
from k8s_incident_agent.targets.resolver import OperationalTargetResolver


class ListOperationalTargetsArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class InspectTargetHealthArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    target_id: str | None = Field(
        default=None,
        description="Optional target ID to inspect. If omitted, inspects the current active target.",
    )


class ListOperationalTargetsTool(AgentTool):
    name = "list_operational_targets"
    description = (
        "List all registered operational targets, their namespaces, and their observed fleet health states."
    )
    args_schema = ListOperationalTargetsArgs

    def __init__(self, resolver: OperationalTargetResolver | None = None) -> None:
        self.resolver = resolver or OperationalTargetResolver()

    async def execute(self, **kwargs: Any) -> ToolResult:
        targets = await self.resolver.list_targets()
        items = [
            {
                "target_id": t.target_id,
                "application_id": t.application_id,
                "namespace": t.namespace,
                "observed_state": t.observed_state,
                "observed_at": t.observed_at.isoformat(),
            }
            for t in targets
        ]
        return ToolResult(
            status="success",
            summary=f"Found {len(items)} operational target(s).",
            data={"targets": items},
        )


class InspectTargetHealthTool(AgentTool):
    name = "inspect_target_health"
    description = (
        "Inspect the detailed health, workloads, generation, and observation state of an operational target."
    )
    args_schema = InspectTargetHealthArgs

    def __init__(
        self,
        resolver: OperationalTargetResolver | None = None,
        target_context: OperationalTargetContext | None = None,
    ) -> None:
        self.resolver = resolver or OperationalTargetResolver()
        self.target_context = target_context

    async def execute(self, **kwargs: Any) -> ToolResult:
        target_id = kwargs.get("target_id") or (
            self.target_context.target_id if self.target_context else None
        )
        if not target_id:
            return ToolResult(
                status="error",
                summary="No target ID specified or available in context.",
                error="TargetNotSpecified",
            )

        context = (
            self.target_context
            if self.target_context and self.target_context.target_id == target_id
            else await self.resolver.resolve(target_id)
        )

        data = {
            "target_id": context.target_id,
            "application_id": context.application_id,
            "namespace": context.namespace,
            "cluster": context.cluster,
            "observed_state": context.observed_state,
            "observed_at": context.observed_at.isoformat(),
            "target_generation": context.target_generation,
            "allowed_operations": sorted(context.allowed_operations),
            "workloads": [{"name": w.name, "ready": w.ready} for w in context.workloads],
            "endpoints": [
                {"name": e.name, "port": e.port, "gateway_port": e.gateway_port, "ready": e.ready}
                for e in context.endpoints
            ],
        }
        return ToolResult(
            status="success",
            summary=f"Target '{context.target_id}' state is {context.observed_state}.",
            data=data,
        )

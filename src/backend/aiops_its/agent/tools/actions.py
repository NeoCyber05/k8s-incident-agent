"""Proposal-only write tools. They never invoke an executor."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from aiops_its.actions.domain import ActionProposalSource, TargetRef
from aiops_its.actions.registry import build_default_action_registry
from aiops_its.agent.tools.base import AgentTool, ToolResult


class _ProposalArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    cluster: str = Field(min_length=1, max_length=128)
    namespace: str = Field(min_length=1, max_length=128)
    reason: str = Field(min_length=1, max_length=512)


class ScaleProposalArgs(_ProposalArgs):
    workload: str = Field(min_length=1, max_length=253)
    replicas: int = Field(ge=0, le=200)
    resource_kind: str = Field(default="Deployment", min_length=1, max_length=64)


class GenericProposalArgs(_ProposalArgs):
    workload: str = Field(min_length=1, max_length=253)
    resource_kind: str = Field(default="Deployment", min_length=1, max_length=64)


class ActionProposalTool(AgentTool):
    mode = "write"
    action_name: str = ""

    def __init__(self, action_service: Any) -> None:
        self.action_service = action_service
        if not self.description:
            self.description = (
                f"Propose {self.name} against a real target. This creates an approval request "
                "and does not execute the change immediately."
            )

    async def execute(self, **kwargs: Any) -> ToolResult:
        cluster = kwargs.pop("cluster")
        namespace = kwargs.pop("namespace")
        reason = kwargs.pop("reason")
        resource_kind = str(kwargs.pop("resource_kind", None) or "Deployment")
        resource_name = str(
            kwargs.pop("workload", None) or kwargs.pop("resource_name", None) or kwargs.pop("pod_name", None) or ""
        )
        if not resource_name:
            raise ValueError("target resource name is required")
        target = TargetRef(
            cluster=cluster,
            namespace=namespace,
            resource_kind=resource_kind,
            resource_name=resource_name,
        )
        request = await self.action_service.propose(
            action_name=self.action_name or self.name,
            action_version="1",
            target=target,
            arguments=kwargs,
            source=ActionProposalSource.ASSISTANT_CONVERSATION,
            reason=reason,
        )
        return ToolResult(
            status="awaiting_approval",
            summary="Approval required",
            data={
                "action_id": request.id,
                "state": request.state.value,
                "fingerprint": request.fingerprint,
                "name": request.action_name,
            },
        )


class ProposeScaleWorkloadTool(ActionProposalTool):
    name = "scale_workload"
    action_name = "scale_workload"
    args_schema = ScaleProposalArgs
    description = (
        "Propose scaling a workload. Creates an approval request rather than executing immediately."
    )


def build_action_proposal_tools(action_service: Any) -> list[AgentTool]:
    registry = build_default_action_registry()
    tools: list[AgentTool] = [ProposeScaleWorkloadTool(action_service)]
    for definition in registry.list():
        if definition.name == "scale_workload":
            continue

        class _Generated(ActionProposalTool):
            name = definition.name
            action_name = definition.name
            args_schema = GenericProposalArgs
            description = (
                f"Propose {definition.name}. Creates an approval request rather than executing immediately."
            )

        tools.append(_Generated(action_service))
    return tools

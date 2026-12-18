"""Proposal-only write tools. They never invoke an executor."""

from __future__ import annotations

from typing import Any
from pydantic import BaseModel, ConfigDict, Field

from k8s_incident_agent.actions.domain import ActionProposalSource, TargetRef
from k8s_incident_agent.actions.registry import build_default_action_registry
from k8s_incident_agent.agent.tools.base import AgentTool, ToolResult


class _ProposalArgs(BaseModel):
    model_config = ConfigDict(extra="ignore")
    reason: str = Field(
        default="proposed by operations assistant",
        min_length=1,
        max_length=512,
    )


class ScaleProposalArgs(_ProposalArgs):
    workload: str = Field(min_length=1, max_length=253)
    replicas: int = Field(ge=0, le=200)
    resource_kind: str = Field(default="Deployment", min_length=1, max_length=64)


class GenericProposalArgs(_ProposalArgs):
    workload: str | None = Field(default=None, min_length=1, max_length=253)
    resource_kind: str = Field(default="Deployment", min_length=1, max_length=64)
    suite_id: str | None = Field(default=None, max_length=128)
    scenario_id: str | None = Field(default=None, max_length=128)


class ActionProposalTool(AgentTool):
    mode = "write"
    action_name: str = ""

    def __init__(
        self,
        action_service: Any,
        context: Any | None = None,
        cluster: str = "kind-kind",
        namespace: str = "default",
    ) -> None:
        self.action_service = action_service
        self.context = context
        self.cluster = cluster
        self.namespace = namespace
        if not self.description:
            self.description = (
                f"Propose {self.name} against a real target. This creates an approval request "
                "and does not execute the change immediately."
            )

    async def execute(self, **kwargs: Any) -> ToolResult:
        cluster = kwargs.pop("cluster", None) or (
            self.context.cluster if self.context else self.cluster
        )
        namespace = kwargs.pop("namespace", None) or (
            self.context.namespace if self.context else self.namespace
        )
        reason = kwargs.pop("reason", "proposed by operations assistant")
        resource_kind = str(kwargs.pop("resource_kind", None) or "Deployment")
        resource_name = str(
            kwargs.pop("workload", None)
            or kwargs.pop("resource_name", None)
            or kwargs.pop("pod_name", None)
            or (self.context.application_id if self.context else "target-resource")
        )

        preconditions: dict[str, Any] = {}
        if self.context and hasattr(self.context, "target_generation") and self.context.target_generation:
            preconditions["target_generation"] = self.context.target_generation

        target = TargetRef(
            cluster=cluster,
            namespace=namespace,
            resource_kind=resource_kind,
            resource_name=resource_name,
        )
        source_correlation_ids = kwargs.pop("source_correlation_ids", None)
        propose_kwargs = {
            "action_name": self.action_name or self.name,
            "action_version": "1",
            "target": target,
            "arguments": kwargs,
            "source": ActionProposalSource.ASSISTANT_CONVERSATION,
            "reason": reason,
            "preconditions": preconditions,
        }
        if source_correlation_ids is not None:
            propose_kwargs["source_correlation_ids"] = source_correlation_ids
        request = await self.action_service.propose(**propose_kwargs)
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


def build_action_proposal_tools(
    action_service: Any,
    context: Any | None = None,
) -> list[AgentTool]:
    registry = build_default_action_registry()
    tools: list[AgentTool] = [ProposeScaleWorkloadTool(action_service, context=context)]
    for definition in registry.list():
        # ITS field actions target devices, not workloads: see agent/tools/its.py.
        if definition.name == "scale_workload" or definition.executor_kind == "its":
            continue

        class _Generated(ActionProposalTool):
            name = definition.name
            action_name = definition.name
            args_schema = GenericProposalArgs
            description = (
                f"Propose {definition.name}. Creates an approval request rather than executing immediately."
            )

        tools.append(_Generated(action_service, context=context))
    return tools

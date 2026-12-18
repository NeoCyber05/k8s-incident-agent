"""Durable approval coordination for AIOpsLab mutating actions."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from k8s_incident_agent.actions.domain import ActionProposalSource, ActionRequest, TargetRef
from k8s_incident_agent.actions.service import ActionService
from k8s_incident_agent.agent.benchmark.protocol import (
    BenchmarkAction,
    classify_benchmark_action,
)
from k8s_incident_agent.agent.benchmark.state import BenchmarkGraphState


WAIT_FOR_APPROVAL = "```\nwait_for_approval()\n```"


class BenchmarkApprovalCoordinator:
    def __init__(self, action_service: ActionService) -> None:
        self.action_service = action_service

    async def propose(
        self,
        action: BenchmarkAction,
        session: BenchmarkGraphState | Any,
        *,
        namespace: str,
        advertised_components: list[str] | tuple[str, ...] | set[str] | None = None,
        verified: bool = False,
    ) -> ActionRequest:
        family = str(_session_field(session, "task_family") or "unknown")
        session_id = str(_session_field(session, "session_id") or "")
        problem_id = str(_session_field(session, "problem_id") or "benchmark")
        step = int(_session_field(session, "step") or 0)
        target = TargetRef(
            cluster="primary",
            namespace=namespace,
            resource_kind="Deployment",
            resource_name=problem_id,
        )
        correlation = {
            "session_id": session_id,
            "problem_id": problem_id,
            "task_family": family,
            "step": str(step),
        }
        action_name, arguments = self._map_action(
            family,
            action,
            advertised_components=advertised_components,
            verified=verified,
        )
        return await self.action_service.propose(
            action_name=action_name,
            action_version="1",
            target=target,
            arguments=arguments,
            source=ActionProposalSource.BENCHMARK_SESSION,
            reason=f"benchmark {family} {action.name}",
            source_correlation_ids=correlation,
            idempotency_key=f"benchmark:{session_id}:{step}:{action.name}",
        )

    def _map_action(
        self,
        family: str,
        action: BenchmarkAction,
        *,
        advertised_components: list[str] | tuple[str, ...] | set[str] | None,
        verified: bool,
    ) -> tuple[str, dict[str, Any]]:
        if action.name == "exec_shell":
            command = str(action.args[0] if action.args else action.kwargs.get("command", ""))
            return "execute_lab_shell", {"command": command}
        if action.name == "submit":
            classify_benchmark_action(
                family,
                action,
                advertised_components=advertised_components,
                verified=verified,
            )
            return _submit_mapping(family, action)
        raise ValueError(f"unsupported approval-gated action {action.name!r}")


def _session_field(session: Any, name: str) -> Any:
    if isinstance(session, Mapping):
        return session.get(name)
    return getattr(session, name, None)


def _submit_mapping(family: str, action: BenchmarkAction) -> tuple[str, dict[str, Any]]:
    if family == "detection":
        return "submit_benchmark_detection", {"value": action.args[0]}
    if family == "localization":
        return "submit_benchmark_localization", {"components": list(action.args[0])}
    if family == "analysis":
        payload = action.args[0] if action.args else dict(action.kwargs)
        return "submit_benchmark_analysis", dict(payload)
    return "submit_benchmark_mitigation", {}

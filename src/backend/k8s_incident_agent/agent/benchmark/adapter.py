"""AIOpsLab-facing agent adapter.

The adapter owns benchmark session history and emits one fenced action. The
benchmark orchestrator remains responsible for executing that action and
returning the next observation. Mutating actions may pause on a durable
approval request and resume later.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from time import perf_counter
import re
from typing import Any, Optional
import uuid

from k8s_incident_agent.actions.domain import ActionState
from k8s_incident_agent.agent.benchmark.approval import WAIT_FOR_APPROVAL, BenchmarkApprovalCoordinator
from k8s_incident_agent.agent.benchmark.graph import DecisionFn, build_benchmark_graph
from k8s_incident_agent.agent.benchmark.protocol import (
    BenchmarkAction,
    BenchmarkCapabilities,
    BenchmarkProtocolError,
    classify_benchmark_action,
    format_fenced_action,
)
from k8s_incident_agent.agent.benchmark.state import BenchmarkGraphState


@dataclass
class _BenchmarkSession:
    session_id: str
    problem_id: str
    task_family: str
    max_steps: int
    namespace: str
    step: int = 0
    history: list[dict[str, Any]] = field(default_factory=list)
    pending_action_id: str | None = None
    pending_action: BenchmarkAction | None = None
    approval_wait_started_at: datetime | None = None
    approval_wait_ended_at: datetime | None = None
    verified: bool = False
    advertised_components: tuple[str, ...] = ()
    decision_seconds: float = 0.0
    approval_wait_seconds: float = 0.0
    execution_seconds: float = 0.0
    problem_desc: str = ""
    instructions: str = ""
    skill_catalog: str = ""


class AiopsItsBenchmarkAgent:
    """Implement the AIOpsLab ``await agent.get_action(observation)`` contract."""

    def __init__(
        self,
        decision_fn: DecisionFn,
        available_actions: dict[str, Any] | list[str] | tuple[str, ...] | set[str],
        *,
        problem_id: str = "unknown-problem",
        task_family: str = "unknown",
        session_id: Optional[str] = None,
        max_steps: int = 30,
        allow_write: bool = False,
        action_service: Any | None = None,
        namespace: str = "test-hotel-reservation",
        advertised_components: list[str] | tuple[str, ...] | None = None,
        approved_commands: list[str] | tuple[str, ...] | None = None,
    ):
        if max_steps < 1:
            raise ValueError("max_steps must be positive")
        self.capabilities = BenchmarkCapabilities.from_advertised(
            available_actions,
            allow_write=allow_write,
        )
        self.session = _BenchmarkSession(
            session_id=session_id or str(uuid.uuid4()),
            problem_id=problem_id,
            task_family=task_family,
            max_steps=max_steps,
            namespace=namespace,
            advertised_components=tuple(advertised_components or ()),
        )
        self._decision_fn = decision_fn
        self._graph = build_benchmark_graph(decision_fn, self.capabilities)
        self._coordinator = (
            BenchmarkApprovalCoordinator(action_service) if action_service is not None else None
        )
        self._action_service = action_service
        self._approved_commands = frozenset(approved_commands or ())

    @staticmethod
    def _read_only_shell(command: str) -> bool:
        if re.search(r"[;&|`$<>\r\n]", command):
            return False
        return bool(re.match(r"^kubectl\s+(?:get|describe|logs|top)\s+", command)
                    or re.match(r"^kubectl\s+rollout\s+status\s+", command))

    def init_context(
        self,
        problem_desc: str,
        instructions: str,
        apis: dict[str, Any] | list[str] | tuple[str, ...] | set[str],
    ) -> None:
        """Store AIOpsLab task text so the first observation is not context-free."""
        if not isinstance(problem_desc, str) or not problem_desc.strip():
            raise BenchmarkProtocolError("problem_desc is required")
        self.session.problem_desc = problem_desc
        self.session.instructions = instructions if isinstance(instructions, str) else ""
        self.capabilities = BenchmarkCapabilities.from_advertised(
            apis,
            allow_write=self.capabilities.allow_write,
        )
        self._graph = build_benchmark_graph(self._decision_fn, self.capabilities)

    @property
    def history(self) -> tuple[dict[str, Any], ...]:
        return tuple(self.session.history)

    @property
    def pending_action_id(self) -> str | None:
        return self.session.pending_action_id

    @property
    def total_duration_seconds(self) -> float:
        return (
            self.session.decision_seconds
            + self.session.approval_wait_seconds
            + self.session.execution_seconds
        )

    async def get_action(self, observation: str) -> str:
        """Return exactly one validated fenced AIOpsLab action."""
        if not isinstance(observation, str):
            raise BenchmarkProtocolError("AIOpsLab observation must be a string")
        if self.session.pending_action_id and self.session.pending_action is not None:
            return await self._resume_pending(observation)
        if self.session.step >= self.session.max_steps:
            raise BenchmarkProtocolError("AIOpsLab benchmark step budget exhausted")
        return await self._decide(observation)

    async def _decide(self, observation: str) -> str:
        started = perf_counter()
        state: BenchmarkGraphState = {
            "session_id": self.session.session_id,
            "problem_id": self.session.problem_id,
            "task_family": self.session.task_family,
            "observation": observation,
            "step": self.session.step,
            "max_steps": self.session.max_steps,
            "available_actions": {
                name: {
                    "requires_write": capability.requires_write,
                    "requires_approval": capability.requires_approval,
                    "description": capability.description,
                }
                for name, capability in self.capabilities.actions.items()
            },
            "allow_write": self.capabilities.allow_write,
            "history": list(self.session.history),
            "namespace": self.session.namespace,
            "advertised_components": list(self.session.advertised_components),
            "verified": self.session.verified,
            "problem_desc": self.session.problem_desc,
            "instructions": self.session.instructions,
            "skill_catalog": self.session.skill_catalog,
        }
        result = await self._graph.ainvoke(state)
        self.session.decision_seconds += perf_counter() - started
        action = result.get("pending_action")
        if not isinstance(action, BenchmarkAction):
            raise BenchmarkProtocolError("Benchmark graph did not return an action")
        if action.name == "exec_shell" and self._coordinator is None:
            command = action.args[0] if len(action.args) == 1 else None
            if not isinstance(command, str):
                raise BenchmarkProtocolError("exec_shell requires one literal command")
            import os
            auto_approve = os.environ.get("AIOPSLAB_AUTO_APPROVE") == "1"
            if not self._read_only_shell(command) and (
                not self.capabilities.allow_write
                or (not auto_approve and command not in self._approved_commands)
            ):
                detail = f": {command}" if command.startswith("kubectl set image ") else ""
                raise BenchmarkProtocolError(f"shell write requires exact operator approval{detail}")
        classification = classify_benchmark_action(
            self.session.task_family,
            action,
            advertised_components=self.session.advertised_components,
            verified=self.session.verified,
        ) if action.name == "submit" else classify_benchmark_action(
            self.session.task_family,
            action,
        )
        capability = self.capabilities.actions.get(action.name)
        requires_approval = bool(
            classification.requires_approval or (capability is not None and capability.requires_approval)
        )
        if self._coordinator is not None and requires_approval:
            request = await self._coordinator.propose(
                action,
                self.session,
                namespace=self.session.namespace,
                advertised_components=self.session.advertised_components,
                verified=self.session.verified,
            )
            self.session.pending_action_id = request.id
            self.session.pending_action = action
            self.session.approval_wait_started_at = datetime.now(timezone.utc)
            self.session.history.append(
                {
                    "step": self.session.step,
                    "observation": observation,
                    "action": WAIT_FOR_APPROVAL,
                    "action_name": "wait_for_approval",
                    "pending_action_id": request.id,
                    "proposed_action": action.render_call(),
                    "requires_write": True,
                }
            )
            self.session.step += 1
            return WAIT_FOR_APPROVAL
        return self._emit(observation, action)

    async def _resume_pending(self, observation: str) -> str:
        if self._action_service is None or self.session.pending_action is None:
            raise BenchmarkProtocolError("pending approval cannot be resumed")
        request = await self._action_service.get(self.session.pending_action_id)
        if request.state is ActionState.AWAITING_APPROVAL:
            return WAIT_FOR_APPROVAL
        self._close_approval_wait()
        pending = self.session.pending_action
        self.session.pending_action_id = None
        self.session.pending_action = None
        if request.state is ActionState.APPROVED:
            return self._emit(observation, pending, count_step=False, consumed_approval=True)
        rejection = (
            f"approval {request.state.value} for {pending.name}; choose another advertised action"
        )
        return await self._decide(rejection)

    def _close_approval_wait(self) -> None:
        ended = datetime.now(timezone.utc)
        started = self.session.approval_wait_started_at
        self.session.approval_wait_ended_at = ended
        if started is not None:
            self.session.approval_wait_seconds += (ended - started).total_seconds()

    def _emit(
        self,
        observation: str,
        action: BenchmarkAction,
        *,
        count_step: bool = True,
        consumed_approval: bool = False,
    ) -> str:
        rendered = format_fenced_action(action)
        self.session.history.append(
            {
                "step": self.session.step,
                "observation": observation,
                "action": rendered,
                "action_name": action.name,
                "requires_write": action.requires_write,
                "consumed_approval": consumed_approval,
            }
        )
        if count_step:
            self.session.step += 1
        if action.name == "exec_shell":
            self.session.verified = True
        return rendered

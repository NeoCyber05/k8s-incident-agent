"""AIOpsLab-facing agent adapter.

The adapter owns benchmark session history and emits one fenced action. The
benchmark orchestrator remains responsible for executing that action and
returning the next observation.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional
import uuid

from aiops_its.agent.benchmark.graph import DecisionFn, build_benchmark_graph
from aiops_its.agent.benchmark.protocol import (
    BenchmarkAction,
    BenchmarkCapabilities,
    BenchmarkProtocolError,
    format_fenced_action,
)
from aiops_its.agent.benchmark.state import BenchmarkGraphState


@dataclass
class _BenchmarkSession:
    session_id: str
    problem_id: str
    task_family: str
    max_steps: int
    step: int = 0
    history: list[dict[str, Any]] = field(default_factory=list)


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
        )
        self._graph = build_benchmark_graph(decision_fn, self.capabilities)

    @property
    def history(self) -> tuple[dict[str, Any], ...]:
        return tuple(self.session.history)

    async def get_action(self, observation: str) -> str:
        """Return exactly one validated fenced AIOpsLab action."""
        if self.session.step >= self.session.max_steps:
            raise BenchmarkProtocolError("AIOpsLab benchmark step budget exhausted")
        if not isinstance(observation, str):
            raise BenchmarkProtocolError("AIOpsLab observation must be a string")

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
                    "description": capability.description,
                }
                for name, capability in self.capabilities.actions.items()
            },
            "allow_write": self.capabilities.allow_write,
            "history": list(self.session.history),
        }
        result = await self._graph.ainvoke(state)
        action = result.get("pending_action")
        if not isinstance(action, BenchmarkAction):
            raise BenchmarkProtocolError("Benchmark graph did not return an action")
        rendered = format_fenced_action(action)
        self.session.history.append(
            {
                "step": self.session.step,
                "observation": observation,
                "action": rendered,
                "action_name": action.name,
                "requires_write": action.requires_write,
            }
        )
        self.session.step += 1
        return rendered

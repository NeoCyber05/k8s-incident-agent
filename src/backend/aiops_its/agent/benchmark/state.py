"""State owned only by the AIOpsLab benchmark runtime."""

from __future__ import annotations

from typing import Any, TypedDict


class BenchmarkGraphState(TypedDict, total=False):
    session_id: str
    problem_id: str
    task_family: str
    observation: str
    step: int
    max_steps: int
    available_actions: dict[str, dict[str, Any]]
    allow_write: bool
    history: list[dict[str, Any]]
    pending_action: Any
    pending_action_id: str | None
    namespace: str
    advertised_components: list[str]
    verified: bool
    decision_seconds: float
    approval_wait_seconds: float
    execution_seconds: float
    error: str | None
    problem_desc: str
    instructions: str
    skill_catalog: str

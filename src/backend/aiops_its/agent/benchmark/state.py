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
    error: str | None

"""Typed state passed through the conversational StateGraph."""

from __future__ import annotations

from typing import Any, TypedDict


class ChatGraphState(TypedDict, total=False):
    run_id: str
    message: str
    history: list[dict[str, str]]
    iteration: int
    max_iterations: int
    requires_evidence: bool
    decision: Any
    pending_tool_calls: list[Any]
    observations: list[dict[str, Any]]
    provider: Any
    tool_registry: Any
    event_sink: Any
    status: str
    error: str | None

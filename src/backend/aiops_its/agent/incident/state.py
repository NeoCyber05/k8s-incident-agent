"""State contract for the production incident graph with ReAct loop support."""

from __future__ import annotations

from typing import Any, TypedDict


class IncidentGraphState(TypedDict, total=False):
    # Runtime identity. ``thread_id`` is the LangGraph checkpoint identity;
    # ``run_id`` remains the business RcaRun identity.
    run_id: str
    thread_id: str
    runtime_mode: str

    # The alert and its resolved service/application context.
    alert: Any
    service_context: dict[str, Any]

    # Evidence is intentionally kept as the existing bounded domain bundle so
    # the graph can sit behind RcaService without changing its public schema.
    bundle: Any
    unavailable_sources: list[str]
    findings: list[dict[str, Any]]

    # ReAct Investigation Loop state
    iteration: int
    max_iterations: int
    pending_tool_calls: list[dict[str, Any]]
    agent_thoughts: list[str]
    executed_tools: list[str]
    # ITS field alerts: deterministic Patient-0 from locate_its_upstream_failure.
    its_upstream: dict[str, Any] | None
    trace_recorder: Any
    trace_events: list[Any]

    # Synthesis/validation state.
    analysis_result: Any
    analysis_attempt: int
    validation_error: str | None
    status: str
    error: str | None

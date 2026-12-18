"""Benchmark-only LangGraph decision graph.

The graph intentionally receives an advertised action set and an observation;
it does not receive Prometheus/Loki clients, database repositories, or any
production mutation tool.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any, Optional

try:
    from langgraph.graph import END, START, StateGraph
except ImportError:  # pragma: no cover - only minimal installations
    END = START = StateGraph = None  # type: ignore[assignment]

from k8s_incident_agent.agent.benchmark.protocol import (
    BenchmarkAction,
    BenchmarkCapabilities,
    BenchmarkProtocolError,
    parse_fenced_action,
)
from k8s_incident_agent.agent.benchmark.state import BenchmarkGraphState


DecisionFn = Callable[[str, BenchmarkGraphState], Awaitable[BenchmarkAction | str] | BenchmarkAction | str]


def build_benchmark_graph(
    decision_fn: DecisionFn,
    capabilities: BenchmarkCapabilities,
) -> Any:
    """Compile the isolated observation-to-action graph."""
    if StateGraph is None:
        raise RuntimeError("LangGraph is required for the AIOpsLab benchmark adapter")

    graph = StateGraph(BenchmarkGraphState)

    async def choose_action(state: BenchmarkGraphState) -> dict[str, Any]:
        selected = decision_fn(state.get("observation", ""), state)
        if hasattr(selected, "__await__"):
            selected = await selected  # type: ignore[misc]
        if isinstance(selected, str):
            action = parse_fenced_action(selected, capabilities)
        elif isinstance(selected, BenchmarkAction):
            action = capabilities.validate(selected)
        else:
            raise TypeError("Benchmark decision function must return BenchmarkAction or fenced string")
        if action.name == "wait_for_approval":
            raise BenchmarkProtocolError("wait_for_approval is an adapter sentinel, not a task action")
        return {"pending_action": action, "error": None}

    graph.add_node("choose_action", choose_action)
    graph.add_edge(START, "choose_action")
    graph.add_edge("choose_action", END)
    return graph.compile()

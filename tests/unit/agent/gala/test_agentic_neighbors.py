"""Predecessor traversal used by investigator agents."""

from __future__ import annotations

from tests.unit.agent.gala.agentic_helpers import chain_graph, key, shared_geo_graph


def test_caller_neighbors_returns_direct_predecessors_sorted() -> None:
    graph = shared_geo_graph()
    names = [k.service_name for k in graph.caller_neighbors(key("geo"))]
    assert names == ["frontend", "profile", "search"]


def test_caller_neighbors_ignores_failure_propagation_flag() -> None:
    # chain_graph edges all have propagates_failure=False; blast_radius would return nothing.
    graph = chain_graph()
    assert graph.blast_radius(key("frontend")) == ()
    assert [k.service_name for k in graph.caller_neighbors(key("frontend"))] == ["gateway"]


def test_caller_neighbors_of_entrypoint_is_empty() -> None:
    assert chain_graph().caller_neighbors(key("gateway")) == ()

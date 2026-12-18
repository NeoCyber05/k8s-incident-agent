"""Unit tests for multi-source dependency graph, merge policy, and bounded traversals."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from k8s_incident_agent.agent.gala.config import GalaConfig
from k8s_incident_agent.agent.gala.models import (
    DependencyGraph,
    EdgeObservation,
    IncidentSnapshot,
    ServiceKey,
    TraceSpan,
)
from k8s_incident_agent.agent.gala.topology import (
    TopologyBuilder,
    blast_radius,
    cause_neighbors,
    traverse,
)


def _key(name: str) -> ServiceKey:
    return ServiceKey(
        target_id="hotel-reservation",
        environment="benchmark",
        namespace="test-hotel-reservation",
        service_name=name,
    )


def _edge(
    caller: str,
    callee: str,
    *,
    source: str = "tempo",
    age_seconds: int = 0,
    propagates_failure: bool = True,
    causal_claim_allowed: bool = True,
    call_count: int = 10,
    error_count: int = 0,
) -> EdgeObservation:
    now = datetime(2026, 9, 23, 10, 0, 0, tzinfo=timezone.utc)
    observed_at = now - timedelta(seconds=age_seconds)
    return EdgeObservation(
        caller=_key(caller),
        callee=_key(callee),
        source=source,  # type: ignore[arg-type]
        observed_at=observed_at,
        call_count=call_count,
        error_count=error_count,
        latency_ms=(5.0,),
        evidence_ids=(f"ev-{caller}-{callee}",),
        propagates_failure=propagates_failure,
        causal_claim_allowed=causal_claim_allowed,
    )


def test_blast_radius_reverses_request_edges() -> None:
    e1 = _edge("frontend", "geo", propagates_failure=True)
    e2 = _edge("search", "geo", propagates_failure=True)
    graph = DependencyGraph(
        nodes=(_key("frontend"), _key("search"), _key("geo")),
        edges=(e1, e2),
        traversable_edges=(e1, e2),
        context_edges=(),
    )

    cause = [k.service_name for k in graph.cause_neighbors(_key("frontend"), depth=1)]
    assert cause == ["geo"]

    blast = [k.service_name for k in graph.blast_radius(_key("geo"), depth=1)]
    assert sorted(blast) == ["frontend", "search"]


def test_stale_and_registry_edges_cannot_claim_observed_propagation() -> None:
    builder = TopologyBuilder(GalaConfig(graph_freshness_seconds=300))
    now = datetime(2026, 9, 23, 10, 0, 0, tzinfo=timezone.utc)

    edges = [
        _edge("a", "b", source="tempo", age_seconds=301),
        _edge("a", "c", source="registry", age_seconds=0, causal_claim_allowed=False),
    ]
    graph = builder.merge(edges, reference_time=now)

    assert graph.traversable_edges == ()
    assert len(graph.context_edges) == 2
    registry_edge = next(e for e in graph.context_edges if e.source == "registry")
    assert registry_edge.causal_claim_allowed is False


def test_traversal_bounds_depth_maximum() -> None:
    e1 = _edge("a", "b")
    graph = DependencyGraph(
        nodes=(_key("a"), _key("b")),
        edges=(e1,),
        traversable_edges=(e1,),
        context_edges=(),
    )

    with pytest.raises(ValueError, match="depth"):
        graph.cause_neighbors(_key("a"), depth=6)


def test_topology_builder_builds_from_snapshot_traces_and_registry() -> None:
    now = datetime(2026, 9, 23, 10, 0, 0, tzinfo=timezone.utc)
    span_parent = TraceSpan(
        trace_id="t1",
        span_id="s1",
        parent_span_id=None,
        service=_key("frontend"),
        operation="GET /",
        started_at=now,
        duration_ms=50.0,
        error=False,
        evidence_id="tempo:t1:s1",
    )
    span_child = TraceSpan(
        trace_id="t1",
        span_id="s2",
        parent_span_id="s1",
        service=_key("geo"),
        operation="GET /geo",
        started_at=now + timedelta(milliseconds=5),
        duration_ms=20.0,
        error=True,
        evidence_id="tempo:t1:s2",
    )

    registry_edge = _edge("frontend", "auth", source="registry", age_seconds=0, causal_claim_allowed=False)

    snapshot = IncidentSnapshot(
        snapshot_id="snap-topo",
        alert_id="alert-1",
        target_id="hotel-reservation",
        environment="benchmark",
        namespace="test-hotel-reservation",
        window_start=now - timedelta(minutes=5),
        window_end=now,
        tau=None,
        metrics=(),
        logs=(),
        traces=(span_parent, span_child),
        registry_dependencies=(registry_edge,),
        base_evidence_ids=(),
        unavailable_sources=(),
    )

    builder = TopologyBuilder(GalaConfig())
    graph = builder.build(snapshot)

    assert len(graph.nodes) >= 3
    # Tempo trace should have created observed edge frontend -> geo
    tempo_edge = next((e for e in graph.traversable_edges if e.source == "tempo"), None)
    assert tempo_edge is not None
    assert tempo_edge.caller.service_name == "frontend"
    assert tempo_edge.callee.service_name == "geo"
    assert tempo_edge.propagates_failure is True  # child span had error=True

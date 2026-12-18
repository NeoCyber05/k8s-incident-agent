"""Unit tests for STRIX trace ranking."""

from __future__ import annotations

from datetime import datetime, timezone
import pytest

from k8s_incident_agent.agent.gala.config import GalaConfig
from k8s_incident_agent.agent.gala.models import (
    DependencyGraph,
    EdgeObservation,
    IncidentSnapshot,
    ServiceKey,
    TraceSpan,
)
from k8s_incident_agent.agent.gala.strix import StrixRanker


def _key(name: str) -> ServiceKey:
    return ServiceKey(
        target_id="hotel-reservation",
        environment="benchmark",
        namespace="test-hotel-reservation",
        service_name=name,
    )


def _span(name: str, duration: float = 10.0, span_id: str = "s1") -> TraceSpan:
    return TraceSpan(
        trace_id="t1",
        span_id=span_id,
        parent_span_id=None,
        service=_key(name),
        operation="GET /",
        started_at=datetime(2026, 9, 23, 10, 0, 0, tzinfo=timezone.utc),
        duration_ms=duration,
        error=False,
        evidence_id=f"tempo:t1:{span_id}",
    )


def _edge(caller: str, callee: str) -> EdgeObservation:
    return EdgeObservation(
        caller=_key(caller),
        callee=_key(callee),
        source="tempo",
        observed_at=datetime(2026, 9, 23, 10, 0, 0, tzinfo=timezone.utc),
        call_count=10,
        error_count=0,
        latency_ms=(10.0,),
        evidence_ids=("ev-1",),
        propagates_failure=False,
        causal_claim_allowed=True,
    )


def test_strix_uses_caller_to_callee_pagerank() -> None:
    # 2 callers pointing to geo: frontend -> geo, search -> geo
    e1 = _edge("frontend", "geo")
    e2 = _edge("search", "geo")
    graph = DependencyGraph(
        nodes=(_key("frontend"), _key("search"), _key("geo")),
        edges=(e1, e2),
        traversable_edges=(e1, e2),
        context_edges=(),
    )

    spans = (
        *[_span("frontend", 20.0, f"f_{i}") for i in range(10)],
        *[_span("search", 15.0, f"s_{i}") for i in range(10)],
        *[_span("geo", 50.0, f"g_{i}") for i in range(10)],
    )

    snapshot = IncidentSnapshot(
        snapshot_id="snap-strix",
        alert_id="alert-1",
        target_id="hotel-reservation",
        environment="benchmark",
        namespace="test-hotel-reservation",
        window_start=datetime(2026, 9, 23, 10, 0, 0, tzinfo=timezone.utc),
        window_end=datetime(2026, 9, 23, 10, 10, 0, tzinfo=timezone.utc),
        tau=None,
        metrics=(),
        logs=(),
        traces=spans,
        registry_dependencies=(),
        base_evidence_ids=(),
        unavailable_sources=(),
    )

    ranker = StrixRanker(GalaConfig())
    ranking = ranker.rank(snapshot, graph)

    assert ranking.status == "ok"
    geo = ranking.by_name("geo")
    assert geo.features["in_degree"] == 2
    assert geo.features["out_degree"] == 0
    assert geo.features["phi2"] > 0


def test_phi1_excludes_under_sampled_service() -> None:
    # Service geo has only 4 spans, but strix_min_samples is 5.
    # Service frontend has 6 spans to pass overall trace quality gate.
    spans = (
        *[_span("frontend", 10.0, f"f_{i}") for i in range(6)],
        *[_span("geo", 10.0, f"g_{i}") for i in range(4)],
    )

    snapshot = IncidentSnapshot(
        snapshot_id="snap-strix-under",
        alert_id="alert-1",
        target_id="hotel-reservation",
        environment="benchmark",
        namespace="test-hotel-reservation",
        window_start=datetime(2026, 9, 23, 10, 0, 0, tzinfo=timezone.utc),
        window_end=datetime(2026, 9, 23, 10, 10, 0, tzinfo=timezone.utc),
        tau=None,
        metrics=(),
        logs=(),
        traces=spans,
        registry_dependencies=(),
        base_evidence_ids=(),
        unavailable_sources=(),
    )

    e1 = _edge("frontend", "geo")
    graph = DependencyGraph(
        nodes=(_key("frontend"), _key("geo")),
        edges=(e1,),
        traversable_edges=(e1,),
        context_edges=(),
    )
    ranker = StrixRanker(GalaConfig(strix_min_samples=5))
    ranking = ranker.rank(snapshot, graph)

    assert ranking.status == "ok"
    geo = ranking.by_name("geo")
    assert "phi1:insufficient_samples" in geo.exclusions


def test_strix_returns_insufficient_data_when_no_traces() -> None:
    snapshot = IncidentSnapshot(
        snapshot_id="snap-strix-empty",
        alert_id="alert-1",
        target_id="hotel-reservation",
        environment="benchmark",
        namespace="test-hotel-reservation",
        window_start=datetime(2026, 9, 23, 10, 0, 0, tzinfo=timezone.utc),
        window_end=datetime(2026, 9, 23, 10, 10, 0, tzinfo=timezone.utc),
        tau=None,
        metrics=(),
        logs=(),
        traces=(),
        registry_dependencies=(),
        base_evidence_ids=(),
        unavailable_sources=(),
    )
    graph = DependencyGraph(nodes=(), edges=(), traversable_edges=(), context_edges=())
    ranking = StrixRanker(GalaConfig()).rank(snapshot, graph)
    assert ranking.status == "insufficient_data"


def test_strix_phi3_and_stable_ties() -> None:
    # Service A calls B. B has high latency, A has low latency.
    # phi3(A) = TotalLatency(A) * max(0, 1 - avg(B)/avg(A)) -> 0 if avg(B) >= avg(A)
    # phi3(B) = TotalLatency(B) * max(0, 1 - 0) = TotalLatency(B)
    e1 = _edge("service-a", "service-b")
    graph = DependencyGraph(
        nodes=(_key("service-a"), _key("service-b")),
        edges=(e1,),
        traversable_edges=(e1,),
        context_edges=(),
    )
    spans = (
        *[_span("service-a", 10.0, f"a_{i}") for i in range(10)],
        *[_span("service-b", 50.0, f"b_{i}") for i in range(10)],
    )
    snapshot = IncidentSnapshot(
        snapshot_id="snap-strix-phi3",
        alert_id="alert-1",
        target_id="hotel-reservation",
        environment="benchmark",
        namespace="test-hotel-reservation",
        window_start=datetime(2026, 9, 23, 10, 0, 0, tzinfo=timezone.utc),
        window_end=datetime(2026, 9, 23, 10, 10, 0, tzinfo=timezone.utc),
        tau=None,
        metrics=(),
        logs=(),
        traces=spans,
        registry_dependencies=(),
        base_evidence_ids=(),
        unavailable_sources=(),
    )
    ranker = StrixRanker(GalaConfig())
    ranking1 = ranker.rank(snapshot, graph)
    ranking2 = ranker.rank(snapshot, graph)

    assert ranking1.status == "ok"
    assert ranking2.status == "ok"
    assert [item.service.service_name for item in ranking1.items] == [item.service.service_name for item in ranking2.items]
    assert [item.score for item in ranking1.items] == [item.score for item in ranking2.items]

    item_a = ranking1.by_name("service-a")
    item_b = ranking1.by_name("service-b")
    assert item_a.features["phi3"] == 0.0
    assert item_b.features["phi3"] == 500.0  # 10 spans * 50ms


def test_strix_quality_gate() -> None:
    # 1. Fewer than 5 spans
    spans_few = tuple(_span("geo", 10.0, f"g_{i}") for i in range(4))
    snap_few = IncidentSnapshot(
        snapshot_id="snap-few",
        alert_id="a1",
        target_id="hotel-reservation",
        environment="benchmark",
        namespace="test-hotel-reservation",
        window_start=datetime(2026, 9, 23, 10, 0, 0, tzinfo=timezone.utc),
        window_end=datetime(2026, 9, 23, 10, 10, 0, tzinfo=timezone.utc),
        tau=None,
        metrics=(),
        logs=(),
        traces=spans_few,
        registry_dependencies=(),
        base_evidence_ids=(),
        unavailable_sources=(),
    )
    graph = DependencyGraph(nodes=(_key("geo"),), edges=(), traversable_edges=(), context_edges=())
    ranker = StrixRanker(GalaConfig())
    res_few = ranker.rank(snap_few, graph)
    assert res_few.status == "insufficient_data"

    # 2. Time delta > 600s
    span_start = TraceSpan(
        trace_id="t1",
        span_id="s1",
        parent_span_id=None,
        service=_key("frontend"),
        operation="GET /",
        started_at=datetime(2026, 9, 23, 10, 0, 0, tzinfo=timezone.utc),
        duration_ms=10.0,
        error=False,
        evidence_id="tempo:t1:s1",
    )
    span_late = TraceSpan(
        trace_id="t1",
        span_id="s2",
        parent_span_id="s1",
        service=_key("geo"),
        operation="GET /geo",
        started_at=datetime(2026, 9, 23, 10, 15, 0, tzinfo=timezone.utc),  # 900s > 600s
        duration_ms=10.0,
        error=False,
        evidence_id="tempo:t1:s2",
    )
    spans_time = (span_start, span_late) * 3  # 6 spans
    snap_time = IncidentSnapshot(
        snapshot_id="snap-time",
        alert_id="a1",
        target_id="hotel-reservation",
        environment="benchmark",
        namespace="test-hotel-reservation",
        window_start=datetime(2026, 9, 23, 10, 0, 0, tzinfo=timezone.utc),
        window_end=datetime(2026, 9, 23, 10, 20, 0, tzinfo=timezone.utc),
        tau=None,
        metrics=(),
        logs=(),
        traces=spans_time,
        registry_dependencies=(),
        base_evidence_ids=(),
        unavailable_sources=(),
    )
    e1 = _edge("frontend", "geo")
    graph_edge = DependencyGraph(
        nodes=(_key("frontend"), _key("geo")),
        edges=(e1,),
        traversable_edges=(e1,),
        context_edges=(),
    )
    res_time = ranker.rank(snap_time, graph_edge)
    assert res_time.status == "insufficient_data"

    # 3. No caller-callee relationship
    spans_no_rel = tuple(_span("service-x", 10.0, f"x_{i}") for i in range(10))
    snap_no_rel = IncidentSnapshot(
        snapshot_id="snap-no-rel",
        alert_id="a1",
        target_id="hotel-reservation",
        environment="benchmark",
        namespace="test-hotel-reservation",
        window_start=datetime(2026, 9, 23, 10, 0, 0, tzinfo=timezone.utc),
        window_end=datetime(2026, 9, 23, 10, 10, 0, tzinfo=timezone.utc),
        tau=None,
        metrics=(),
        logs=(),
        traces=spans_no_rel,
        registry_dependencies=(),
        base_evidence_ids=(),
        unavailable_sources=(),
    )
    graph_no_edge = DependencyGraph(nodes=(_key("service-x"),), edges=(), traversable_edges=(), context_edges=())
    res_no_rel = ranker.rank(snap_no_rel, graph_no_edge)
    assert res_no_rel.status == "insufficient_data"


def test_competition_ranks_share_rank_on_ties() -> None:
    from k8s_incident_agent.agent.gala.strix import _competition_ranks

    ranks = _competition_ranks({_key("a"): 1.0, _key("b"): 3.0, _key("c"): 3.0, _key("d"): 0.5})
    assert ranks == {_key("b"): 1, _key("c"): 1, _key("a"): 3, _key("d"): 4}

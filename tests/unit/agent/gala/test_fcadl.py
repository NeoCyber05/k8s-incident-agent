"""Unit tests for deterministic FC-ADL localization and mass-preserving RWR."""

from __future__ import annotations

from datetime import datetime, timezone
import numpy as np
import pytest

from k8s_incident_agent.agent.gala.config import GalaConfig
from k8s_incident_agent.agent.gala.fcadl import (
    DeltaGraph,
    FcAdlLocalizer,
    ProbabilityMassError,
    RwrResult,
    build_delta_graph,
    random_walk_with_restart,
    series_column_key,
)
from k8s_incident_agent.agent.gala.models import (
    DependencyGraph,
    EdgeObservation,
    IncidentSnapshot,
    MetricPoint,
    MetricSeries,
    ServiceKey,
)


def test_rwr_redistributes_dangling_mass_to_personalization() -> None:
    weights = np.array([[0.0, 1.0], [0.0, 0.0]])
    p0 = np.array([0.75, 0.25])
    result = random_walk_with_restart(weights, p0, alpha=0.15)

    assert result.probabilities.sum() == pytest.approx(1.0, abs=1e-12)
    assert result.converged is True
    assert result.iterations > 0
    # Mass must flow towards node 1 since node 0 points to node 1, and node 1 redistributes to p0
    assert result.probabilities[1] > 0.0


def test_rwr_raises_on_mass_leak() -> None:
    # A negative or non-normalizing transition simulation
    weights = np.array([[0.0, 1.0], [1.0, 0.0]])
    p0 = np.array([0.5, 0.5])
    # Valid RWR should not raise
    res = random_walk_with_restart(weights, p0, alpha=0.15)
    assert res.converged is True

    # But invalid mass tolerance should fail if tolerance is violated
    with pytest.raises(ProbabilityMassError):
        # We simulate a case where mass cannot be preserved (e.g. invalid p0 sum)
        random_walk_with_restart(weights, np.array([0.5, 0.4]), alpha=0.15, mass_tolerance=1e-12)


def test_series_column_key_is_deterministic_and_unique() -> None:
    labels1 = {"service": "checkout", "__name__": "latency", "env": "prod"}
    labels2 = {"service": "checkout", "__name__": "errors", "env": "prod"}
    labels3 = {"service": "checkout", "__name__": "latency", "env": "prod"}

    key1 = series_column_key(labels1)
    key2 = series_column_key(labels2)
    key3 = series_column_key(labels3)

    assert key1 == key3
    assert key1 != key2
    assert "checkout" in key1
    assert "latency" in key1


def test_build_delta_graph_orientation_and_penalty() -> None:
    svc_caller = ServiceKey("target", "prod", "default", "frontend")
    svc_callee = ServiceKey("target", "prod", "default", "cart")
    col_caller = "frontend:latency"
    col_callee = "cart:latency"
    columns = [col_caller, col_callee]

    # Normal vs abnormal affinity matrices:
    # cart and frontend have strong abnormal correlation shift
    a_norm = np.array([[1.0, 0.1], [0.1, 1.0]])
    a_abnorm = np.array([[1.0, 0.9], [0.9, 1.0]])

    # Dependency edge from frontend to cart
    edge_runtime = EdgeObservation(
        caller=svc_caller,
        callee=svc_callee,
        source="tempo",
        observed_at=datetime(2026, 9, 23, tzinfo=timezone.utc),
        call_count=10,
        error_count=0,
        latency_ms=(10.0,),
        evidence_ids=("ev-trace-1",),
        propagates_failure=True,
        causal_claim_allowed=True,
    )
    dep_graph = DependencyGraph(
        nodes=(svc_caller, svc_callee),
        edges=(edge_runtime,),
        traversable_edges=(edge_runtime,),
        context_edges=(),
    )

    delta_graph = build_delta_graph(
        a_normal=a_norm,
        a_abnormal=a_abnorm,
        column_keys=columns,
        dependency_graph=dep_graph,
        col_to_service={col_caller: svc_caller, col_callee: svc_callee},
    )

    assert isinstance(delta_graph, DeltaGraph)
    assert delta_graph.delta_g.shape == (2, 2)
    # Diagonal should be zero
    assert delta_graph.delta_g[0, 0] == 0.0
    assert delta_graph.delta_g[1, 1] == 0.0

    # Since frontend -> cart exists in dependency graph, transition matrix should orient caller -> callee
    # weight from frontend (index 0) to cart (index 1) should be positive
    assert delta_graph.transition_matrix[0, 1] > 0.0


def test_fcadl_localizer_aggregation_and_determinism() -> None:
    svc_a = ServiceKey("hotel", "benchmark", "default", "geo")
    svc_b = ServiceKey("hotel", "benchmark", "default", "frontend")

    # 4 series for svc_a, 2 series for svc_b
    def _make_series(svc: ServiceKey, name: str, base_val: float) -> MetricSeries:
        points = tuple(
            MetricPoint(timestamp=datetime.fromtimestamp(1000 + i * 15, tz=timezone.utc), value=base_val + i * 0.1)
            for i in range(10)
        )
        return MetricSeries(
            series_id=f"{svc.service_name}:{name}",
            service=svc,
            metric_name=name,
            labels=(("service", svc.service_name), ("__name__", name)),
            points=points,
            evidence_id="ev-1",
        )

    series_list = (
        _make_series(svc_a, "lat_p50", 10.0),
        _make_series(svc_a, "lat_p90", 20.0),
        _make_series(svc_a, "lat_p99", 50.0),
        _make_series(svc_a, "errors", 1.0),
        _make_series(svc_b, "lat_p50", 5.0),
        _make_series(svc_b, "errors", 0.0),
    )

    snapshot = IncidentSnapshot(
        snapshot_id="snap-test",
        alert_id="alert-1",
        target_id="hotel",
        environment="benchmark",
        namespace="default",
        window_start=datetime.fromtimestamp(1000, tz=timezone.utc),
        window_end=datetime.fromtimestamp(1150, tz=timezone.utc),
        tau=None,
        metrics=series_list,
        logs=(),
        traces=(),
        registry_dependencies=(),
        base_evidence_ids=("ev-1",),
        unavailable_sources=(),
    )

    dep_graph = DependencyGraph(nodes=(svc_a, svc_b), edges=(), traversable_edges=(), context_edges=())
    config = GalaConfig()
    localizer = FcAdlLocalizer(config=config)

    ranking1 = localizer.localize(snapshot, dep_graph)
    ranking2 = localizer.localize(snapshot, dep_graph)

    assert ranking1.modality == "fcadl"
    assert ranking1.status == "ok"
    assert len(ranking1.items) == 2
    # Determinism: rankings on identical inputs are identical
    assert ranking1.items[0].service == ranking2.items[0].service
    assert ranking1.items[0].score == pytest.approx(ranking2.items[0].score)
    assert ranking1.items[1].service == ranking2.items[1].service
    assert ranking1.items[1].score == pytest.approx(ranking2.items[1].score)


def test_fcadl_missing_data() -> None:
    svc_a = ServiceKey("hotel", "benchmark", "default", "geo")
    dep_graph = DependencyGraph(nodes=(svc_a,), edges=(), traversable_edges=(), context_edges=())
    localizer = FcAdlLocalizer(config=GalaConfig())

    # Case 1: Only 1 metric series (N < 2)
    single_series = MetricSeries(
        series_id="geo:lat",
        service=svc_a,
        metric_name="latency",
        labels=(("service", "geo"),),
        points=tuple(MetricPoint(timestamp=datetime.fromtimestamp(1000 + i * 15, tz=timezone.utc), value=10.0) for i in range(10)),
        evidence_id="ev-1",
    )
    snap_single = IncidentSnapshot(
        snapshot_id="snap-single",
        alert_id="alert-1",
        target_id="hotel",
        environment="benchmark",
        namespace="default",
        window_start=datetime.fromtimestamp(1000, tz=timezone.utc),
        window_end=datetime.fromtimestamp(1150, tz=timezone.utc),
        tau=None,
        metrics=(single_series,),
        logs=(),
        traces=(),
        registry_dependencies=(),
        base_evidence_ids=(),
        unavailable_sources=(),
    )
    res_single = localizer.localize(snap_single, dep_graph)
    assert res_single.status == "insufficient_data"

    # Case 2: 2 series, but one series has > 20% null points (missing timestamps after alignment)
    # Series 1 has 10 points
    s1 = single_series
    # Series 2 only has 2 points in the same time range -> null ratio = 8/10 = 80% > 20%
    s2 = MetricSeries(
        series_id="geo:cpu",
        service=svc_a,
        metric_name="cpu",
        labels=(("service", "geo"),),
        points=tuple(MetricPoint(timestamp=datetime.fromtimestamp(1000 + i * 15, tz=timezone.utc), value=5.0) for i in range(2)),
        evidence_id="ev-2",
    )
    snap_null = IncidentSnapshot(
        snapshot_id="snap-null",
        alert_id="alert-1",
        target_id="hotel",
        environment="benchmark",
        namespace="default",
        window_start=datetime.fromtimestamp(1000, tz=timezone.utc),
        window_end=datetime.fromtimestamp(1150, tz=timezone.utc),
        tau=None,
        metrics=(s1, s2),
        logs=(),
        traces=(),
        registry_dependencies=(),
        base_evidence_ids=(),
        unavailable_sources=(),
    )
    res_null = localizer.localize(snap_null, dep_graph)
    assert res_null.status == "insufficient_data"


def test_fcadl_tau_split() -> None:
    svc_a = ServiceKey("hotel", "benchmark", "default", "geo")
    svc_b = ServiceKey("hotel", "benchmark", "default", "frontend")
    dep_graph = DependencyGraph(nodes=(svc_a, svc_b), edges=(), traversable_edges=(), context_edges=())
    localizer = FcAdlLocalizer(config=GalaConfig())

    # Create 10 points at t = 1000, 1015, ..., 1135
    def _make_series(svc: ServiceKey, name: str) -> MetricSeries:
        return MetricSeries(
            series_id=f"{svc.service_name}:{name}",
            service=svc,
            metric_name=name,
            labels=(("service", svc.service_name),),
            points=tuple(MetricPoint(timestamp=datetime.fromtimestamp(1000 + i * 15, tz=timezone.utc), value=float(i)) for i in range(10)),
            evidence_id="ev-1",
        )

    series = (_make_series(svc_a, "lat"), _make_series(svc_b, "lat"))

    # Case 1: tau is set very early (t = 1015) so normal window has only 1 point (< 3)
    snap_early_tau = IncidentSnapshot(
        snapshot_id="snap-early",
        alert_id="alert-1",
        target_id="hotel",
        environment="benchmark",
        namespace="default",
        window_start=datetime.fromtimestamp(1000, tz=timezone.utc),
        window_end=datetime.fromtimestamp(1150, tz=timezone.utc),
        tau=datetime.fromtimestamp(1015, tz=timezone.utc),
        metrics=series,
        logs=(),
        traces=(),
        registry_dependencies=(),
        base_evidence_ids=(),
        unavailable_sources=(),
    )
    res_early = localizer.localize(snap_early_tau, dep_graph)
    assert res_early.status == "insufficient_data"

    # Case 2: tau is set very late (t = 1130) so abnormal window has only 1 point (< 3)
    snap_late_tau = IncidentSnapshot(
        snapshot_id="snap-late",
        alert_id="alert-1",
        target_id="hotel",
        environment="benchmark",
        namespace="default",
        window_start=datetime.fromtimestamp(1000, tz=timezone.utc),
        window_end=datetime.fromtimestamp(1150, tz=timezone.utc),
        tau=datetime.fromtimestamp(1130, tz=timezone.utc),
        metrics=series,
        logs=(),
        traces=(),
        registry_dependencies=(),
        base_evidence_ids=(),
        unavailable_sources=(),
    )
    res_late = localizer.localize(snap_late_tau, dep_graph)
    assert res_late.status == "insufficient_data"


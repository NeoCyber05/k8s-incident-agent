from __future__ import annotations

from k8s_incident_agent.detection.smart.models import DataStatus
from k8s_incident_agent.detection.smart.service import SmartDetectionService, derive_observation_id
from tests.unit.detection.smart.helpers import context, monitor, series


def test_evaluate_anomaly_fans_out_one_result_per_series():
    spec = monitor("anomaly", algorithm="rolling_basic", seasonality=None, rolling_window_evaluations=3)
    s1 = series([1.0, 1.0, 1.0, 1.0], entity="CAM-01")
    s2 = series([1.0, 1.0, 1.0, 9999.0], entity="CAM-02")
    results = SmartDetectionService().evaluate(spec, (s1, s2), context(180))
    assert len(results) == 2
    assert results[0].key.entity_id == "CAM-01"
    assert results[1].key.entity_id == "CAM-02"


def test_evaluate_forecast_fans_out_one_result_per_series():
    spec = monitor("forecast")
    s1 = series([float(i) for i in range(40)], entity="DEV-01", metric=spec.expression, unit=spec.unit)
    s2 = series([float(i) for i in range(40)], entity="DEV-02", metric=spec.expression, unit=spec.unit)
    results = SmartDetectionService().evaluate(spec, (s1, s2), context(2340, maintenance=()))
    assert len(results) == 2
    assert {r.key.entity_id for r in results} == {"DEV-01", "DEV-02"}


def test_evaluate_outlier_passes_all_peers_through_in_one_call():
    spec = monitor("outlier")
    peers = tuple(
        series([v] * 5, entity=f"CAM-{i}", metric="rtsp_response_latency", unit="seconds")
        for i, v in enumerate([0.045, 0.047, 0.044, 0.180])
    )
    results = SmartDetectionService().evaluate(spec, peers, context(240))
    assert len(results) == 4
    assert all(r.data_status == DataStatus.READY for r in results)
    assert {r.key.entity_id for r in results if r.anomalous} == {"CAM-3"}


def test_evaluate_outlier_empty_series_returns_empty_results():
    spec = monitor("outlier")
    results = SmartDetectionService().evaluate(spec, (), context(240))
    assert results == ()


def test_derive_observation_id_is_stable_for_the_same_stale_observed_at():
    s1 = series([1.0, 2.0], observed_at=60.0)
    s2 = series([1.0, 2.0], observed_at=60.0)
    assert derive_observation_id(s1) == derive_observation_id(s2)


def test_derive_observation_id_orders_lexicographically_with_timestamp():
    older = series([1.0], observed_at=60.0)
    newer = series([1.0], observed_at=120.0)
    assert derive_observation_id(older) < derive_observation_id(newer)


def test_derive_observation_id_handles_missing_observed_at():
    s = series([1.0])
    s = s.__class__(s.key, (), s.unit, None, s.metadata)
    assert derive_observation_id(s) == "none"

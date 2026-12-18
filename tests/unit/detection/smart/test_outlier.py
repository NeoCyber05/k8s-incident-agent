from __future__ import annotations

from k8s_incident_agent.detection.smart.models import DataStatus
from k8s_incident_agent.detection.smart.outlier import evaluate_outliers
from tests.unit.detection.smart.helpers import context, monitor, series


def _peers(values, **overrides):
    return tuple(
        series([v] * 5, entity=f"CAM-{i}", metric="rtsp_response_latency", unit="seconds", **overrides)
        for i, v in enumerate(values)
    )


def test_one_outlier_with_four_comparable_peers():
    peers = _peers([0.045, 0.047, 0.044, 0.180])
    results = evaluate_outliers(monitor("outlier"), peers, context(240))
    assert {r.key.entity_id for r in results if r.anomalous} == {"CAM-3"}
    assert all(r.data_status == DataStatus.READY for r in results)
    flagged = next(r for r in results if r.key.entity_id == "CAM-3")
    assert flagged.details["peer_count"] == 4
    assert set(flagged.details["peer_ids"]) == {"CAM-0", "CAM-1", "CAM-2", "CAM-3"}


def test_all_peers_shifted_together_is_not_a_lone_outlier():
    peers = _peers([0.180, 0.182, 0.179, 0.181])
    results = evaluate_outliers(monitor("outlier"), peers, context(240))
    assert not any(r.anomalous for r in results)
    assert all(r.data_status == DataStatus.READY for r in results)


def test_mad_zero_uses_resolution_floor_not_divide_by_zero():
    peers = _peers([0.045, 0.045, 0.045, 0.045])
    results = evaluate_outliers(monitor("outlier"), peers, context(240))
    assert not any(r.anomalous for r in results)
    assert all(r.data_status == DataStatus.READY for r in results)
    for r in results:
        assert r.details["score"] == 0.0


def test_minimum_peers_not_met_is_insufficient_data():
    peers = _peers([0.045, 0.047, 0.044])
    results = evaluate_outliers(monitor("outlier"), peers, context(240))
    assert all(r.data_status == DataStatus.INSUFFICIENT_DATA for r in results)
    assert all(r.anomalous is None for r in results)


def test_missing_model_metadata_excludes_peer_not_whole_group():
    good = _peers([0.045, 0.047, 0.044, 0.180])
    bad = series([0.050] * 5, entity="CAM-4", metric="rtsp_response_latency", unit="seconds", model="")
    results = evaluate_outliers(monitor("outlier"), good + (bad,), context(240))
    by_id = {r.key.entity_id: r for r in results}
    assert by_id["CAM-4"].data_status == DataStatus.ERROR
    assert "missing group metadata" in by_id["CAM-4"].reason
    assert by_id["CAM-3"].anomalous is True
    assert by_id["CAM-3"].data_status == DataStatus.READY


def test_unequal_probe_semantics_is_rejected_not_pooled():
    good = _peers([0.045, 0.047, 0.044, 0.180])
    mismatched = series(
        [0.050] * 5, entity="CAM-4", metric="rtsp_response_latency", unit="seconds",
    )
    mismatched = mismatched.__class__(
        mismatched.key, mismatched.samples, mismatched.unit, mismatched.observed_at,
        {**mismatched.metadata, "probe_semantics": "tcp_connect_time"},
    )
    results = evaluate_outliers(monitor("outlier"), good + (mismatched,), context(240))
    by_id = {r.key.entity_id: r for r in results}
    assert by_id["CAM-4"].data_status == DataStatus.ERROR
    assert "group mismatch" in by_id["CAM-4"].reason
    assert by_id["CAM-3"].anomalous is True


def test_unequal_unit_is_rejected_not_pooled():
    good = _peers([0.045, 0.047, 0.044, 0.180])
    wrong_unit = series([50.0] * 5, entity="CAM-4", metric="rtsp_response_latency", unit="milliseconds")
    results = evaluate_outliers(monitor("outlier"), good + (wrong_unit,), context(240))
    by_id = {r.key.entity_id: r for r in results}
    assert by_id["CAM-4"].data_status == DataStatus.ERROR
    assert "unit mismatch" in by_id["CAM-4"].reason
    assert by_id["CAM-3"].anomalous is True


def test_real_and_simulator_source_mixing_is_rejected_not_pooled():
    good = _peers([0.045, 0.047, 0.044, 0.180])
    real_peer = series(
        [0.050] * 5, entity="CAM-4", metric="rtsp_response_latency", unit="seconds", segment="real",
    )
    results = evaluate_outliers(monitor("outlier"), good + (real_peer,), context(240))
    by_id = {r.key.entity_id: r for r in results}
    assert by_id["CAM-4"].data_status == DataStatus.ERROR
    assert "group mismatch" in by_id["CAM-4"].reason
    assert by_id["CAM-3"].anomalous is True

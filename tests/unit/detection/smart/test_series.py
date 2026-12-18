"""Tests for pure series alignment/budget/validation logic (Task 2)."""

from __future__ import annotations

import pytest

from k8s_incident_agent.detection.smart.config import OutlierSpec
from k8s_incident_agent.detection.smart.models import Sample
from k8s_incident_agent.detection.smart.series import (
    MAX_BATCH_SIZE,
    MAX_POINTS_PER_SERIES_QUERY,
    MAX_SERIES_PER_MONITOR,
    EntityBindingError,
    SeriesBudgetExceeded,
    SeriesValidationError,
    align_samples,
    batched,
    build_query,
    coverage_ratio,
    entity_label_kind,
    lookback_seconds,
    prepare_series,
    validate_expression,
    validate_monitor_bindings,
)

from .helpers import context, monitor


def _ctx():
    return context(600.0)


# -- align_samples ----------------------------------------------------------


def test_no_zero_fill_for_missing_bucket():
    prepared = align_samples((Sample(0, 45), Sample(120, 47)), step_seconds=60)
    assert prepared == ((0, 45.0), (60, None), (120, 47.0))


def test_align_samples_empty_input():
    assert align_samples((), step_seconds=60) == ()


def test_align_samples_full_coverage():
    prepared = align_samples((Sample(0, 1), Sample(60, 2), Sample(120, 3)), step_seconds=60)
    assert prepared == ((0, 1.0), (60, 2.0), (120, 3.0))


def test_align_samples_rejects_duplicate_timestamps():
    with pytest.raises(ValueError, match="duplicate timestamps"):
        align_samples((Sample(0, 1), Sample(0, 2)), step_seconds=60)


def test_align_samples_rejects_off_grid_timestamp():
    with pytest.raises(ValueError, match="not aligned"):
        align_samples((Sample(0, 1), Sample(37, 2)), step_seconds=60)


def test_coverage_ratio_from_expected_buckets_not_point_count():
    aligned = align_samples((Sample(0, 1), Sample(180, 2)), step_seconds=60)
    # 4 expected buckets (0, 60, 120, 180), only 2 present.
    assert coverage_ratio(aligned) == pytest.approx(0.5)


def test_coverage_ratio_empty_is_zero():
    assert coverage_ratio(()) == 0.0


# -- lookback_seconds ---------------------------------------------------------


def test_lookback_seconds_seasonal_anomaly_uses_retention_days():
    spec = monitor("anomaly")
    assert lookback_seconds(spec) == pytest.approx(28 * 86400.0)


def test_lookback_seconds_forecast_uses_fit_window():
    spec = monitor("forecast")
    assert lookback_seconds(spec) == pytest.approx(7200.0)


def test_lookback_seconds_outlier_uses_window_seconds():
    spec = monitor("outlier")
    assert lookback_seconds(spec) == pytest.approx(300.0)


def test_lookback_seconds_rolling_basic_uses_window_evaluations():
    spec = monitor(
        "anomaly",
        algorithm="rolling_basic",
        seasonality=None,
        retention_days=None,
        rolling_window_evaluations=120,
    )
    assert lookback_seconds(spec) == pytest.approx(120 * 60.0)


def test_lookback_seconds_capped_at_28_days():
    spec = monitor("forecast", fit_window_seconds=60 * 24 * 3600, horizon_seconds=3600)
    from k8s_incident_agent.detection.smart.series import MAX_LOOKBACK_SECONDS

    assert lookback_seconds(spec) == MAX_LOOKBACK_SECONDS


# -- entity_label_kind / validate_expression / validate_monitor_bindings ------


def test_entity_label_kind_known_labels():
    assert entity_label_kind("device_id") == "device"
    assert entity_label_kind("cabinet_id") == "cabinet"


def test_entity_label_kind_rejects_unknown_label():
    with pytest.raises(EntityBindingError):
        entity_label_kind("mount_id")


def test_validate_expression_accepts_bare_metric_name():
    validate_expression(monitor("anomaly"))


def test_validate_expression_rejects_non_bare_expression():
    spec = monitor("anomaly", expression="sum(its_camera_bitrate_kbps)")
    with pytest.raises(SeriesValidationError, match="not a bare metric name"):
        validate_expression(spec)


def test_validate_expression_rejects_decision_metric_input():
    spec = monitor("anomaly", expression="its_smart_alarm_active")
    with pytest.raises(SeriesValidationError, match="decision"):
        validate_expression(spec)


def test_validate_monitor_bindings_skips_disabled_monitor_with_bad_entity_label():
    disabled = monitor(
        "forecast",
        monitor_id="storage-capacity-forecast",
        enabled=False,
        entity_label="mount_id",
        activation_reason="missing_storage_telemetry",
        limit=None,
        volume_labels=(),
    )
    # Disabled monitors are exempt (storage pilot config has entity_label
    # mount_id, which the topology does not model yet); only enabled
    # monitors must bind successfully at startup.
    validate_monitor_bindings([disabled])


def test_validate_monitor_bindings_raises_for_enabled_unbindable_monitor():
    bad = monitor("anomaly", entity_label="mount_id")
    with pytest.raises(EntityBindingError):
        validate_monitor_bindings([bad])


# -- build_query / batched ----------------------------------------------------


def test_build_query_renders_escaped_alternation():
    spec = monitor("anomaly")
    query = build_query(spec, ["CAM-01", "CAM-02"])
    assert query == r'its_camera_bitrate_kbps{device_id=~"CAM\-01|CAM\-02"}'


def test_build_query_escapes_regex_metacharacters():
    spec = monitor("anomaly")
    query = build_query(spec, ["CAM.01"])
    assert query == r'its_camera_bitrate_kbps{device_id=~"CAM\.01"}'


def test_build_query_rejects_empty_batch():
    with pytest.raises(EntityBindingError):
        build_query(monitor("anomaly"), [])


def test_build_query_rejects_oversized_batch():
    ids = [f"CAM-{i:02d}" for i in range(MAX_BATCH_SIZE + 1)]
    with pytest.raises(SeriesBudgetExceeded):
        build_query(monitor("anomaly"), ids)


def test_batched_splits_preserving_order():
    assert batched(["a", "b", "c", "d", "e"], 2) == [("a", "b"), ("c", "d"), ("e",)]


# -- prepare_series -------------------------------------------------------------


def _rows(entity_id, values, *, unit=None, extra_labels=None):
    metric = {"device_id": entity_id}
    if unit is not None:
        metric["unit"] = unit
    if extra_labels:
        metric.update(extra_labels)
    return {"metric": metric, "values": [[ts, str(v)] for ts, v in values]}


def test_prepare_series_masks_incomplete_buckets_not_zero():
    spec = monitor("anomaly")
    items = [_rows("CAM-01", [(0, 45), (120, 47)])]
    (series,) = prepare_series(items, spec, _ctx(), {"CAM-01": {"model": "test-camera"}})
    timestamps = [sample.timestamp for sample in series.samples]
    assert timestamps == [0, 120]  # the missing 60s bucket is absent, not a zero sample


def test_prepare_series_rejects_duplicate_timestamps():
    spec = monitor("anomaly")
    items = [_rows("CAM-01", [(0, 45), (0, 46)])]
    with pytest.raises(ValueError, match="duplicate timestamps"):
        prepare_series(items, spec, _ctx(), {"CAM-01": {"model": "test-camera"}})


def test_prepare_series_rejects_nonfinite_values():
    spec = monitor("anomaly")
    items = [_rows("CAM-01", [(0, 45)])]
    items[0]["values"] = [[0, "NaN"]]
    with pytest.raises(SeriesValidationError, match="non-finite"):
        prepare_series(items, spec, _ctx(), {"CAM-01": {"model": "test-camera"}})


def test_prepare_series_rejects_wrong_unit():
    spec = monitor("anomaly")
    items = [_rows("CAM-01", [(0, 45)], unit="mbps")]
    with pytest.raises(SeriesValidationError, match="unit"):
        prepare_series(items, spec, _ctx(), {"CAM-01": {"model": "test-camera"}})


def test_prepare_series_rejects_same_id_across_sources():
    spec = monitor("anomaly")
    items = [
        _rows("CAM-01", [(0, 45)], extra_labels={"segment": "simulator"}),
        _rows("CAM-01", [(0, 45)], extra_labels={"segment": "real"}),
    ]
    with pytest.raises(SeriesValidationError, match="conflicting label sets"):
        prepare_series(items, spec, _ctx(), {"CAM-01": {"model": "test-camera"}})


def test_prepare_series_rejects_unknown_model_for_outlier_peer_grouping():
    spec = monitor("outlier")
    assert "model" in spec.group_fields
    items = [_rows("CAM-01", [(0, 0.01)])]
    with pytest.raises(SeriesValidationError, match="unknown model|no known model"):
        prepare_series(items, spec, _ctx(), {"CAM-01": {}})


def test_prepare_series_rejects_over_max_series():
    spec = monitor("anomaly")
    items = [_rows(f"CAM-{i:03d}", [(0, 1)]) for i in range(MAX_SERIES_PER_MONITOR + 1)]
    metadata = {f"CAM-{i:03d}": {"model": "test-camera"} for i in range(MAX_SERIES_PER_MONITOR + 1)}
    with pytest.raises(SeriesBudgetExceeded, match="exceeds max"):
        prepare_series(items, spec, _ctx(), metadata)


def test_prepare_series_rejects_over_max_points():
    spec = monitor("anomaly")
    values = [(i * 60, 1.0) for i in range(MAX_POINTS_PER_SERIES_QUERY + 1)]
    items = [_rows("CAM-01", values)]
    with pytest.raises(SeriesBudgetExceeded, match="points"):
        prepare_series(items, spec, _ctx(), {"CAM-01": {"model": "test-camera"}})


def test_prepare_series_missing_entity_label_is_rejected():
    spec = monitor("anomaly")
    items = [{"metric": {}, "values": [[0, "1"]]}]
    with pytest.raises(SeriesValidationError, match="missing entity label"):
        prepare_series(items, spec, _ctx(), {})


def test_prepare_series_stores_coverage_ratio_in_metadata():
    spec = monitor("anomaly")
    items = [_rows("CAM-01", [(0, 45), (120, 47)])]
    (series,) = prepare_series(items, spec, _ctx(), {"CAM-01": {"model": "test-camera"}})
    assert float(series.metadata["coverage_ratio"]) == pytest.approx(2 / 3, abs=1e-3)

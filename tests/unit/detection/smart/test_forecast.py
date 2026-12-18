"""Tests for the robust_linear forecast algorithm (Task 4)."""

from __future__ import annotations

import math

import pytest

from k8s_incident_agent.detection.smart.forecast import (
    MAX_HINDCAST_ERROR_FLOOR_MULTIPLE,
    MIN_HINDCAST_ORIGINS,
    crossing_eta,
    evaluate_forecast,
    fit_forecast,
)
from k8s_incident_agent.detection.smart.models import DataStatus, EvaluationContext, Sample, Series, SeriesKey

from .helpers import context, monitor

_STEP = 300.0  # 5-minute cadence keeps fixtures small; fit_window=7200s -> 24 points, horizon=1800s -> 6 steps.


def _forecast_monitor(**overrides):
    return monitor("forecast", evaluation_interval_seconds=_STEP, **overrides)


def _pseudo_noise(index: int, seed: float) -> float:
    """Deterministic, non-periodic-looking "noise" in [-0.5, 0.5).

    Not real randomness -- a fixed hash-like function of ``index``/``seed``
    -- so tests are fully reproducible, but different ``seed`` values give
    genuinely different sequences (used to keep a held-out fixture distinct
    from whatever fixture calibrated a quality threshold).
    """

    x = math.sin(index * 12.9898 + seed * 78.233) * 43758.5453
    return (x - math.floor(x)) - 0.5


def _series_from_pairs(pairs: list[tuple[float, float]], *, entity: str = "CAB-01", metric: str = "cabinet_temp", unit: str = "celsius") -> Series:
    key = SeriesKey("vietops-local", "simulator", "test", "its-traffic-network", metric, entity, ())
    samples = tuple(Sample(ts, value) for ts, value in pairs)
    return Series(
        key,
        samples,
        unit,
        samples[-1].timestamp if samples else None,
        {"site": "pilot", "device_type": "cabinet", "model": "test-cabinet", "probe_semantics": "sensor"},
    )


def _ramp_pairs(
    evaluated_at: float,
    slope_per_second: float,
    current_value: float,
    *,
    step: float = _STEP,
    hours_of_history: float = 30.0,
    noise_amp: float = 0.0,
    seed: float = 0.0,
    exact_last_point: bool = True,
) -> list[tuple[float, float]]:
    count = int(hours_of_history * 3600.0 / step)
    start = evaluated_at - (count - 1) * step
    pairs: list[tuple[float, float]] = []
    for i in range(count):
        ts = start + i * step
        value = current_value - slope_per_second * (evaluated_at - ts)
        is_last = i == count - 1
        if noise_amp and not (exact_last_point and is_last):
            value += 2.0 * noise_amp * _pseudo_noise(i, seed)
        pairs.append((ts, value))
    return pairs


def _ramp_series(evaluated_at: float, slope_per_second: float, current_value: float, **kwargs) -> Series:
    pairs = _ramp_pairs(evaluated_at, slope_per_second, current_value, **kwargs)
    return _series_from_pairs(pairs)


# -- crossing_eta -------------------------------------------------------------


def test_eta_is_seconds_and_conditioned_on_limit():
    observed, slope_per_second, limit = 55.0, 0.5 / 60.0, 70.0
    assert crossing_eta(observed, slope_per_second, limit, "above") == pytest.approx(1800)
    assert crossing_eta(55.0, slope_per_second, 65.0, "above") == pytest.approx(1200)


def test_crossing_eta_already_crossed_is_zero():
    assert crossing_eta(70.0, 0.5 / 60.0, 65.0, "above") == 0.0
    assert crossing_eta(60.0, -0.5 / 60.0, 65.0, "below") == 0.0


def test_crossing_eta_wrong_direction_is_none():
    # Trending down while the dangerous side is "above" the limit.
    assert crossing_eta(55.0, -0.1 / 60.0, 70.0, "above") is None


def test_crossing_eta_zero_slope_is_none():
    assert crossing_eta(55.0, 0.0, 70.0, "above") is None


def test_crossing_eta_both_direction_is_none():
    assert crossing_eta(55.0, 0.5 / 60.0, 70.0, "both") is None


# -- fit_forecast ---------------------------------------------------------


def test_fit_forecast_clean_ramp_passes_quality():
    evaluated_at = 1_000_000.0
    slope = 0.5 / 60.0
    pairs = _ramp_pairs(evaluated_at, slope, 55.0, noise_amp=0.02, seed=1.0)
    fit = fit_forecast(
        pairs, horizon_seconds=1800, floor=0.1 * MAX_HINDCAST_ERROR_FLOOR_MULTIPLE,
        fit_window_seconds=7200, step_seconds=_STEP, min_hindcast_coverage=0.8,
    )
    assert fit.quality_ok, fit.quality_reason
    assert fit.hindcast_origin_count >= MIN_HINDCAST_ORIGINS
    assert fit.slope_per_second == pytest.approx(slope, abs=5e-4)
    assert fit.prediction_at_horizon == pytest.approx(55.0 + slope * 1800, abs=1.0)


def test_fit_forecast_insufficient_history_is_insufficient_hindcast():
    evaluated_at = 1_000_000.0
    slope = 0.5 / 60.0
    # Only enough history for the live window itself -- no prehistory for
    # the 20 required disjoint hindcast origins.
    pairs = _ramp_pairs(evaluated_at, slope, 55.0, hours_of_history=2.0)
    fit = fit_forecast(
        pairs, horizon_seconds=1800, floor=0.8,
        fit_window_seconds=7200, step_seconds=_STEP,
    )
    assert not fit.quality_ok
    assert fit.quality_reason == "insufficient_hindcast"
    assert math.isnan(fit.prediction_lower)


def test_fit_forecast_noisy_data_exceeds_error_floor():
    evaluated_at = 1_000_000.0
    pairs = _ramp_pairs(evaluated_at, 0.0, 50.0, noise_amp=5.0, seed=3.0, exact_last_point=False)
    fit = fit_forecast(
        pairs, horizon_seconds=1800, floor=0.1,
        fit_window_seconds=7200, step_seconds=_STEP,
    )
    assert not fit.quality_ok
    assert fit.quality_reason == "hindcast_error_exceeds_floor"


def test_fit_forecast_recent_discontinuity_is_flagged():
    evaluated_at = 1_000_000.0
    pairs = _ramp_pairs(evaluated_at, 0.001, 50.0, noise_amp=0.02, seed=4.0)
    # Disk-cleanup-style sudden drop at "now": the trend must not be read
    # as continuing smoothly through this reset.
    last_ts, last_value = pairs[-1]
    pairs[-1] = (last_ts, last_value - 20.0)
    fit = fit_forecast(
        pairs, horizon_seconds=1800, floor=0.8,
        fit_window_seconds=7200, step_seconds=_STEP,
    )
    assert not fit.quality_ok
    assert fit.quality_reason == "unmodelled_discontinuity"


def test_fit_forecast_invalid_floor_is_rejected():
    evaluated_at = 1_000_000.0
    pairs = _ramp_pairs(evaluated_at, 0.5 / 60.0, 55.0, noise_amp=0.02, seed=5.0)
    fit = fit_forecast(
        pairs, horizon_seconds=1800, floor=0.0,
        fit_window_seconds=7200, step_seconds=_STEP,
    )
    assert not fit.quality_ok
    assert fit.quality_reason == "invalid_quality_floor"


# -- evaluate_forecast ------------------------------------------------------


def test_thermal_ramp_predicts_crossing_and_alarms():
    evaluated_at = 2_000_000.0
    spec = _forecast_monitor(limit=65.0, direction="above", resolution_floor=0.1)
    slope = 0.5 / 60.0  # design doc worked example: 0.5C/min, observed 55C, limit 65C -> ETA 20min.
    series = _ramp_series(evaluated_at, slope, 55.0, noise_amp=0.02, seed=10.0)
    result = evaluate_forecast(spec, series, context(evaluated_at))

    assert result.data_status == DataStatus.READY
    assert result.anomalous is True
    assert result.details["central_eta_seconds"] == pytest.approx(1200, abs=120)
    assert result.details["bound_eta_seconds"] <= 1800


def test_flat_trend_does_not_alarm():
    evaluated_at = 2_000_000.0
    spec = _forecast_monitor(limit=65.0, direction="above", resolution_floor=0.1)
    # Slowly moving *away* from the limit.
    series = _ramp_series(evaluated_at, -0.01 / 60.0, 40.0, noise_amp=0.05, seed=11.0)
    result = evaluate_forecast(spec, series, context(evaluated_at))

    assert result.data_status == DataStatus.READY
    assert result.anomalous is False
    assert result.details["bound_eta_seconds"] is None or result.details["bound_eta_seconds"] > 1800


def test_sensor_spike_does_not_cause_false_alarm():
    evaluated_at = 2_000_000.0
    spec = _forecast_monitor(limit=65.0, direction="above", resolution_floor=0.1)
    pairs = _ramp_pairs(evaluated_at, 0.0005 / 60.0, 40.0, noise_amp=0.05, seed=12.0)
    last_ts, last_value = pairs[-1]
    pairs[-1] = (last_ts, last_value + 30.0)  # one-off sensor glitch
    series = _series_from_pairs(pairs)
    result = evaluate_forecast(spec, series, context(evaluated_at))

    assert result.anomalous is not True


def test_missing_coverage_is_warming_up():
    evaluated_at = 2_000_000.0
    spec = _forecast_monitor(limit=65.0, direction="above", resolution_floor=0.1)
    pairs = _ramp_pairs(evaluated_at, 0.5 / 60.0, 55.0, noise_amp=0.02, seed=13.0)
    # Drop most samples inside the live fit window to break coverage.
    live_start = evaluated_at - 7200.0
    last_index = len(pairs) - 1
    sparse_pairs = [
        (ts, value)
        for i, (ts, value) in enumerate(pairs)
        if ts < live_start or i % 3 == 0 or i == last_index
    ]
    series = _series_from_pairs(sparse_pairs)
    result = evaluate_forecast(spec, series, context(evaluated_at))

    assert result.data_status == DataStatus.WARMING_UP
    assert result.anomalous is None
    assert "coverage" in result.reason


def test_insufficient_hindcast_is_warming_up():
    evaluated_at = 2_000_000.0
    spec = _forecast_monitor(limit=65.0, direction="above", resolution_floor=0.1)
    series = _ramp_series(evaluated_at, 0.5 / 60.0, 55.0, hours_of_history=2.5, noise_amp=0.02, seed=14.0)
    result = evaluate_forecast(spec, series, context(evaluated_at))

    assert result.data_status == DataStatus.WARMING_UP
    assert result.anomalous is None
    assert result.details["quality_reason"] == "insufficient_hindcast"


def test_disk_cleanup_discontinuity_is_not_a_continuation_of_trend():
    evaluated_at = 2_000_000.0
    spec = _forecast_monitor(limit=65.0, direction="above", resolution_floor=0.1, fit_window_seconds=21600, horizon_seconds=7200)
    pairs = _ramp_pairs(
        evaluated_at, 0.001, 50.0, noise_amp=0.02, seed=15.0,
        hours_of_history=48.0,
    )
    last_ts, last_value = pairs[-1]
    pairs[-1] = (last_ts, last_value - 20.0)  # cleanup frees space / resets the gauge
    series = _series_from_pairs(pairs)
    result = evaluate_forecast(spec, series, context(evaluated_at))

    assert result.data_status == DataStatus.WARMING_UP
    assert result.anomalous is None
    assert result.details["quality_reason"] == "unmodelled_discontinuity"


def test_counter_value_type_is_rejected():
    evaluated_at = 2_000_000.0
    spec = _forecast_monitor(limit=65.0, direction="above", resolution_floor=0.1, value_type="counter")
    series = _ramp_series(evaluated_at, 0.5 / 60.0, 55.0, noise_amp=0.02, seed=16.0)
    result = evaluate_forecast(spec, series, context(evaluated_at))

    assert result.data_status == DataStatus.ERROR
    assert result.anomalous is None
    assert "rate-converted" in result.reason


def test_training_cutoff_after_evaluated_at_raises():
    spec = _forecast_monitor()
    series = _ramp_series(2_000_000.0, 0.5 / 60.0, 55.0, noise_amp=0.0)
    bad_ctx = EvaluationContext(2_000_000.0, 2_000_001.0)
    with pytest.raises(ValueError):
        evaluate_forecast(spec, series, bad_ctx)


# -- held-out coverage validation -------------------------------------------


def test_prediction_interval_coverage_on_held_out_fixture():
    """The 90% hindcast band, calibrated on one fixture, should also cover
    a *separate* held-out fixture it never saw -- this is the circularity
    check: calibration uses seed=20.0, validation uses an entirely
    different noise realization (seed=21.0) generated independently.
    """

    evaluated_at = 3_000_000.0
    slope = 0.002  # value units per second
    base = 30.0

    calibration_pairs = _ramp_pairs(
        evaluated_at, slope, base, noise_amp=0.3, seed=20.0, hours_of_history=40.0, exact_last_point=False,
    )
    fit = fit_forecast(
        calibration_pairs, horizon_seconds=1800, floor=5.0,
        fit_window_seconds=7200, step_seconds=_STEP, min_hindcast_coverage=0.8,
    )
    assert fit.quality_ok, fit.quality_reason
    q_low = fit.prediction_lower - fit.prediction_at_horizon
    q_high = fit.prediction_upper - fit.prediction_at_horizon

    def _true_value(ts: float) -> float:
        return base + slope * (ts - evaluated_at)

    held_out_origin_count = 10
    inside = 0
    for k in range(held_out_origin_count):
        origin_ts = evaluated_at + 3600.0 * k
        target_ts = origin_ts + 1800.0
        predicted = fit.intercept_at_reference + fit.slope_per_second * (target_ts - fit.reference_time)
        actual = _true_value(target_ts) + 2.0 * 0.3 * _pseudo_noise(k, seed=21.0)
        if predicted + q_low <= actual <= predicted + q_high:
            inside += 1

    coverage = inside / held_out_origin_count
    assert coverage >= 0.5

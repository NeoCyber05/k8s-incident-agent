"""Tests for the seasonal_robust / rolling_basic anomaly algorithms (Task 3)."""

from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest

from k8s_incident_agent.detection.smart.models import DataStatus, EvaluationContext, Sample, Series, SeriesKey
from k8s_incident_agent.detection.smart.seasonal import evaluate_anomaly, seasonal_slot

from .helpers import context, monitor

_TZ = "Asia/Ho_Chi_Minh"
_STEP = 900.0  # 15-minute buckets, matching the default slot_minutes.


def _series(samples: list[Sample], *, observed_at: float | None = None) -> Series:
    key = SeriesKey("vietops-local", "simulator", "test", "its-traffic-network", "bitrate", "CAM-01", ())
    return Series(
        key,
        tuple(samples),
        "kbps",
        observed_at if observed_at is not None else samples[-1].timestamp,
        {"site": "pilot", "device_type": "camera", "model": "test-camera", "probe_semantics": "rtsp_options_response"},
    )


def _synthetic_value(ts: float) -> float:
    """Deterministic 28-day hourly rush/day-night, weekday/weekend pattern."""

    local = datetime.fromtimestamp(ts, tz=timezone.utc).astimezone(ZoneInfo(_TZ))
    hour = local.hour + local.minute / 60.0
    is_weekend = local.weekday() >= 5

    if hour < 6 or hour >= 22:
        base = 1500.0  # overnight floor
    elif not is_weekend and (7.5 <= hour < 9.5 or 16.5 <= hour < 18.5):
        base = 6000.0  # weekday rush-hour peak
    elif not is_weekend:
        base = 4500.0  # weekday daytime
    else:
        base = 3500.0  # weekend daytime

    # Small deterministic (non-random) day-to-day jitter so MAD is nonzero.
    jitter = (local.toordinal() * 7) % 50
    return base + jitter


def _build_history(start_local: datetime, days: int) -> list[Sample]:
    start_ts = start_local.timestamp()
    count = int(days * 86400 / _STEP)
    return [Sample(start_ts + i * _STEP, _synthetic_value(start_ts + i * _STEP)) for i in range(count)]


# A fixed Monday 00:00 local start, 28 full days of history before "today".
_HISTORY_START = datetime(2026, 9, 7, 0, 0, tzinfo=ZoneInfo(_TZ))  # Monday


def _anomaly_monitor(**overrides):
    return monitor("anomaly", evaluation_interval_seconds=900, **overrides)


# -- seasonal_slot ------------------------------------------------------------


def test_weekly_slot_uses_local_day_and_time():
    # Sunday 17:00 UTC is Monday 00:00 in Vietnam (UTC+7).
    t = datetime(2026, 10, 4, 17, tzinfo=timezone.utc).timestamp()
    assert seasonal_slot(t, "Asia/Ho_Chi_Minh", "weekly") == 0


def test_daily_slot_ignores_weekday():
    monday = datetime(2026, 9, 7, 9, 0, tzinfo=ZoneInfo(_TZ)).timestamp()
    tuesday = datetime(2026, 9, 8, 9, 0, tzinfo=ZoneInfo(_TZ)).timestamp()
    assert seasonal_slot(monday, _TZ, "daily") == seasonal_slot(tuesday, _TZ, "daily")


def test_weekly_slot_distinguishes_weekday():
    monday = datetime(2026, 9, 7, 9, 0, tzinfo=ZoneInfo(_TZ)).timestamp()
    tuesday = datetime(2026, 9, 8, 9, 0, tzinfo=ZoneInfo(_TZ)).timestamp()
    assert seasonal_slot(monday, _TZ, "weekly") != seasonal_slot(tuesday, _TZ, "weekly")


def test_utc_local_slot_boundary_crosses_midnight():
    # 23:50 UTC on a weekday is past local midnight the next day in Vietnam.
    before_midnight_utc = datetime(2026, 9, 9, 16, 50, tzinfo=timezone.utc).timestamp()  # 23:50 local
    after_midnight_utc = datetime(2026, 9, 9, 17, 5, tzinfo=timezone.utc).timestamp()  # 00:05 local next day
    assert seasonal_slot(before_midnight_utc, _TZ, "daily") != seasonal_slot(after_midnight_utc, _TZ, "daily")


# -- seasonal_robust: normal / abnormal -------------------------------------


def test_scheduled_low_nighttime_bitrate_does_not_fire():
    history = _build_history(_HISTORY_START, 28)
    evaluated_at = history[-1].timestamp + _STEP
    night_value = _synthetic_value(evaluated_at)
    samples = history + [Sample(evaluated_at, night_value)]
    series = _series(samples)
    spec = _anomaly_monitor()
    ctx = context(evaluated_at)

    result = evaluate_anomaly(spec, series, ctx)

    assert result.data_status == DataStatus.READY
    assert result.anomalous is False


def test_daytime_drop_from_normal_range_fires():
    history = _build_history(_HISTORY_START, 28)
    # Evaluate at a weekday daytime slot (not rush hour, not weekend) where
    # the normal range is ~4500-4550 kbps.
    evaluated_at = datetime(2026, 10, 5, 11, 0, tzinfo=ZoneInfo(_TZ)).timestamp()  # Monday 11:00 local
    assert evaluated_at > history[-1].timestamp - _STEP  # sanity: within/near history tail
    samples = [s for s in history if s.timestamp < evaluated_at] + [Sample(evaluated_at, 1500.0)]
    series = _series(samples)
    spec = _anomaly_monitor()
    ctx = context(evaluated_at)

    result = evaluate_anomaly(spec, series, ctx)

    assert result.data_status == DataStatus.READY
    assert result.anomalous is True
    assert result.details["baseline"] > 4000.0
    assert result.details["observed"] == 1500.0


def test_single_spike_scores_outside_band_without_asserting_lifecycle():
    history = _build_history(_HISTORY_START, 28)
    evaluated_at = datetime(2026, 10, 5, 11, 0, tzinfo=ZoneInfo(_TZ)).timestamp()
    samples = [s for s in history if s.timestamp < evaluated_at] + [Sample(evaluated_at, 9000.0)]
    series = _series(samples)
    spec = _anomaly_monitor(direction="both")
    ctx = context(evaluated_at)

    result = evaluate_anomaly(spec, series, ctx)

    assert result.data_status == DataStatus.READY
    assert result.anomalous is True
    assert result.details["score"] > 0


# -- cold start / coverage ----------------------------------------------------


def test_three_cycle_warmup_is_not_a_false_alarm():
    # Only 10 days of history: fewer than the 3 complete weekly cycles needed.
    history = _build_history(_HISTORY_START, 10)
    evaluated_at = history[-1].timestamp + _STEP
    samples = history + [Sample(evaluated_at, 1500.0)]
    series = _series(samples)
    spec = _anomaly_monitor(retention_days=21)
    ctx = context(evaluated_at)

    result = evaluate_anomaly(spec, series, ctx)

    assert result.data_status == DataStatus.WARMING_UP
    assert result.anomalous is None


def test_under_covered_target_slot_warms_up_even_with_long_history():
    history = _build_history(_HISTORY_START, 28)
    evaluated_at = history[-1].timestamp + _STEP
    target_slot = seasonal_slot(evaluated_at, _TZ, "weekly")

    # Strip all but one historical occurrence of the target slot, leaving the
    # rest of the series fully covered.
    kept: list[Sample] = []
    seen_target_occurrences = 0
    for sample in history:
        if seasonal_slot(sample.timestamp, _TZ, "weekly") == target_slot:
            seen_target_occurrences += 1
            if seen_target_occurrences > 1:
                continue
        kept.append(sample)

    samples = kept + [Sample(evaluated_at, 1500.0)]
    series = _series(samples)
    spec = _anomaly_monitor()
    ctx = context(evaluated_at)

    result = evaluate_anomaly(spec, series, ctx)

    assert result.data_status == DataStatus.WARMING_UP
    assert result.anomalous is None
    assert result.details["cycles_present"] < 3


# -- maintenance exclusion ----------------------------------------------------


def test_maintenance_window_suppresses_alarm():
    history = _build_history(_HISTORY_START, 28)
    evaluated_at = datetime(2026, 10, 5, 11, 0, tzinfo=ZoneInfo(_TZ)).timestamp()
    samples = [s for s in history if s.timestamp < evaluated_at] + [Sample(evaluated_at, 1500.0)]
    series = _series(samples)
    spec = _anomaly_monitor()
    maintenance = ((evaluated_at - 60.0, evaluated_at + 60.0),)
    ctx = EvaluationContext(evaluated_at, evaluated_at - 300.0, maintenance)

    result = evaluate_anomaly(spec, series, ctx)

    assert result.data_status == DataStatus.READY
    assert result.anomalous is False
    assert result.details.get("maintenance_suppressed") is True


def test_maintenance_window_excluded_from_training_baseline():
    history = _build_history(_HISTORY_START, 28)
    evaluated_at = datetime(2026, 10, 5, 11, 0, tzinfo=ZoneInfo(_TZ)).timestamp()
    samples_without_outage = [s for s in history if s.timestamp < evaluated_at]

    # Inject an outage-like spike across one full day in the training window,
    # but mark that day as maintenance; the baseline must ignore it.
    outage_day_start = datetime(2026, 9, 14, 0, 0, tzinfo=ZoneInfo(_TZ)).timestamp()
    outage_day_end = outage_day_start + 86400.0
    polluted = [
        Sample(s.timestamp, 50000.0) if outage_day_start <= s.timestamp < outage_day_end else s
        for s in samples_without_outage
    ]
    series_clean = _series(samples_without_outage + [Sample(evaluated_at, 1500.0)])
    series_polluted = _series(polluted + [Sample(evaluated_at, 1500.0)])
    spec = _anomaly_monitor()
    ctx = EvaluationContext(evaluated_at, evaluated_at - 300.0, ((outage_day_start, outage_day_end),))

    result_clean = evaluate_anomaly(spec, series_clean, ctx)
    result_polluted = evaluate_anomaly(spec, series_polluted, ctx)

    assert result_clean.details["baseline"] == pytest.approx(result_polluted.details["baseline"])


# -- no-future-leak ------------------------------------------------------------


def test_training_never_uses_points_after_training_cutoff():
    history = _build_history(_HISTORY_START, 28)
    evaluated_at = datetime(2026, 10, 5, 11, 0, tzinfo=ZoneInfo(_TZ)).timestamp()
    samples = [s for s in history if s.timestamp < evaluated_at] + [Sample(evaluated_at, 1500.0)]
    series_baseline = _series(samples)
    spec = _anomaly_monitor()
    ctx = context(evaluated_at)

    baseline_result = evaluate_anomaly(spec, series_baseline, ctx)

    # Inject extreme future-timestamped points (after training_cutoff, even
    # after evaluated_at) and confirm they cannot change the computed band.
    future_junk = [
        Sample(evaluated_at + _STEP, 999999.0),
        Sample(evaluated_at + 2 * _STEP, -999999.0),
    ]
    series_with_future = _series(samples + future_junk, observed_at=future_junk[-1].timestamp)

    leaked_result = evaluate_anomaly(spec, series_with_future, ctx)

    assert leaked_result.details["baseline"] == pytest.approx(baseline_result.details["baseline"])
    assert leaked_result.details["lower"] == pytest.approx(baseline_result.details["lower"])
    assert leaked_result.details["upper"] == pytest.approx(baseline_result.details["upper"])


# -- rolling_basic -------------------------------------------------------------


def _rolling_ctx(evaluated_at: float) -> EvaluationContext:
    # Unlike the seasonal fixture's 900s slots, rolling_basic tests use a 60s
    # step with tiny windows; context()'s fixed 300s lag would swallow the
    # whole training window, so use a minimal cutoff instead.
    return EvaluationContext(evaluated_at, evaluated_at - 1.0, ())


def test_rolling_basic_warms_up_before_full_window():
    spec = monitor("anomaly", algorithm="rolling_basic", seasonality=None, rolling_window_evaluations=20)
    samples = [Sample(i * 60.0, 100.0) for i in range(5)]
    evaluated_at = 5 * 60.0
    series = _series(samples + [Sample(evaluated_at, 100.0)])
    ctx = _rolling_ctx(evaluated_at)

    result = evaluate_anomaly(spec, series, ctx)

    assert result.data_status == DataStatus.WARMING_UP
    assert result.anomalous is None


def test_rolling_basic_never_includes_current_point_in_baseline():
    spec = monitor("anomaly", algorithm="rolling_basic", seasonality=None, rolling_window_evaluations=5, direction="both")
    history = [Sample(i * 60.0, 100.0) for i in range(5)]
    evaluated_at = 5 * 60.0
    samples = history + [Sample(evaluated_at, 999999.0)]
    series = _series(samples)
    ctx = _rolling_ctx(evaluated_at)

    result = evaluate_anomaly(spec, series, ctx)

    assert result.data_status == DataStatus.READY
    assert result.details["baseline"] == pytest.approx(100.0)
    assert result.anomalous is True


def test_rolling_basic_flags_drop_outside_band():
    spec = monitor(
        "anomaly", algorithm="rolling_basic", seasonality=None, rolling_window_evaluations=10, resolution_floor=5.0
    )
    history = [Sample(i * 60.0, 100.0 + (i % 2)) for i in range(10)]
    evaluated_at = 10 * 60.0
    samples = history + [Sample(evaluated_at, 20.0)]
    series = _series(samples)
    ctx = _rolling_ctx(evaluated_at)

    result = evaluate_anomaly(spec, series, ctx)

    assert result.data_status == DataStatus.READY
    assert result.anomalous is True


# -- missing current observation ----------------------------------------------


def test_missing_current_observation_is_insufficient_data():
    history = _build_history(_HISTORY_START, 28)
    evaluated_at = history[-1].timestamp + _STEP
    series = _series(history)  # no sample at evaluated_at
    spec = _anomaly_monitor()
    ctx = context(evaluated_at)

    result = evaluate_anomaly(spec, series, ctx)

    assert result.data_status == DataStatus.INSUFFICIENT_DATA
    assert result.anomalous is None


def test_training_cutoff_after_evaluated_at_is_rejected():
    history = _build_history(_HISTORY_START, 28)
    evaluated_at = history[-1].timestamp
    series = _series(history)
    spec = _anomaly_monitor()
    bad_ctx = EvaluationContext(evaluated_at, evaluated_at + 1.0, ())

    with pytest.raises(ValueError, match="training_cutoff"):
        evaluate_anomaly(spec, series, bad_ctx)

"""Task 12: replay harness chronological-integrity, metrics edge cases, and
smoke tests that the replay engine actually calls Task 3/4/5/6's real
functions (not a reimplementation).
"""

from __future__ import annotations

from aiops_its.benchmarks.its.smart_alerting import metrics, replay
from aiops_its.benchmarks.its.smart_alerting.replay import (
    calibrate,
    camera_seasonal_case,
    chronological_split,
    disk_forecast_case,
    inject_fault,
    latency_peer_case,
    missing_data_case,
    replay_case,
    replay_worker_restart,
    thermal_forecast_case,
)
from aiops_its.detection.smart.models import Sample


def series(values):
    return type("S", (), {"samples": tuple(Sample(float(i * 60), float(v)) for i, v in enumerate(values))})()


# ---------------------------------------------------------------------------
# The required red test, verbatim per the plan (adapted to this module's API)
# ---------------------------------------------------------------------------


def test_future_fault_is_not_training_data():
    samples = series(range(100)).samples
    t1, t2, t3 = 1800.0, 3600.0, 4500.0
    split = chronological_split(samples, train_end=t1, validation_end=t2)
    assert max(p.timestamp for p in split.train) < min(p.timestamp for p in split.test)
    original = calibrate(split.train, split.validation)
    changed_test = inject_fault(split.test, at=t3)
    changed_split = chronological_split(split.train + split.validation + changed_test, train_end=t1, validation_end=t2)
    assert calibrate(changed_split.train, changed_split.validation) == original


# ---------------------------------------------------------------------------
# chronological_split / inject_fault / calibrate, individually
# ---------------------------------------------------------------------------


def test_chronological_split_boundaries_are_half_open_by_timestamp():
    samples = series(range(10)).samples  # timestamps 0, 60, ..., 540
    split = chronological_split(samples, train_end=180.0, validation_end=360.0)
    assert [s.timestamp for s in split.train] == [0.0, 60.0, 120.0]
    assert [s.timestamp for s in split.validation] == [180.0, 240.0, 300.0]
    assert [s.timestamp for s in split.test] == [360.0, 420.0, 480.0, 540.0]


def test_inject_fault_never_mutates_input():
    samples = series(range(10)).samples
    before = tuple(samples)
    _ = inject_fault(samples, at=120.0, magnitude=5.0, duration=60.0)
    assert samples == before


def test_inject_fault_returns_new_tuple_with_additive_change_in_window():
    samples = series([1.0] * 5).samples  # timestamps 0,60,120,180,240
    faulted = inject_fault(samples, at=60.0, magnitude=9.0, duration=120.0)
    assert faulted is not samples
    assert [s.value for s in faulted] == [1.0, 10.0, 10.0, 1.0, 1.0]


def test_calibrate_is_deterministic_given_same_train_validation():
    samples = series(range(50)).samples
    split = chronological_split(samples, train_end=600.0, validation_end=1200.0)
    first = calibrate(split.train, split.validation)
    second = calibrate(split.train, split.validation)
    assert first == second


def test_calibrate_empty_train_does_not_crash():
    result = calibrate((), ())
    assert result["validation_coverage"] is None
    assert result["train_n"] == 0


# ---------------------------------------------------------------------------
# metrics.py edge cases
# ---------------------------------------------------------------------------


def test_precision_recall_zero_events_reports_none_not_fabricated_perfect_score():
    result = metrics.precision_recall(fault_windows=(), firing_events=())
    assert result["precision"]["value"] is None
    assert result["recall"]["value"] is None


def test_precision_recall_false_positive_with_no_ground_truth_is_not_hidden():
    result = metrics.precision_recall(fault_windows=(), firing_events=(100.0,))
    # No ground truth to recall, but precision must reflect that this firing matched nothing.
    assert result["recall"]["value"] is None
    assert result["precision"]["value"] == 0.0


def test_missed_event_excluded_from_mttd_never_zero_filled():
    result = metrics.mean_time_to_detect(fault_windows=((1000.0, 1300.0),), firing_events=())
    assert result["value"] is None
    assert result["note"] is not None


def test_mttd_mixed_hit_and_miss_averages_only_the_hit():
    # One fault detected 120s after its start, one fault never detected.
    fault_windows = ((1000.0, 1300.0), (5000.0, 5300.0))
    firing_events = (1120.0,)
    result = metrics.mean_time_to_detect(fault_windows, firing_events, tolerance_seconds=60.0)
    assert result["value"] == 120.0
    assert result["n"] == 1
    assert "1 of 2" in result["note"]


def test_false_positives_per_device_day_zero_duration_is_none_not_divide_by_zero():
    result = metrics.false_positives_per_device_day(fault_windows=(), firing_events=(1.0,), series_duration_seconds=0.0)
    assert result["value"] is None


# ---------------------------------------------------------------------------
# replay_case smoke tests: real Task 3/4/5/6 functions actually get called
# ---------------------------------------------------------------------------


def test_replay_case_anomaly_detects_injected_drop_with_smart_detector():
    case = camera_seasonal_case(seed=7)
    result = replay_case(case, "smart", "replay", seed=7)
    assert result.synthetic is True
    assert "synthetic" in result.provenance.lower()
    match = metrics.event_match(result.fault_windows, result.firing_events, tolerance_seconds=3 * 3600.0)
    detected = [v for v in match["matched"].values() if v is not None]
    assert detected, "smart detector should flag the injected night-time drop at least once"


def test_replay_case_anomaly_static_detector_also_runs_on_same_stream():
    case = camera_seasonal_case(seed=7)
    smart = replay_case(case, "smart", "replay", seed=7)
    static = replay_case(case, "static", "replay", seed=7)
    assert smart.fault_windows == static.fault_windows  # identical raw stream/injected fault for both.
    assert static.calibration is not None  # static detector's whole policy is the calibrate() band.


def test_replay_case_outlier_flags_the_faulted_peer():
    case = latency_peer_case(seed=7)
    result = replay_case(case, "smart", "replay", seed=7)
    match = metrics.event_match(result.fault_windows, result.firing_events, tolerance_seconds=600.0)
    assert any(v is not None for v in match["matched"].values())


def test_replay_case_forecast_reaches_ready_and_predicts_crossing():
    case = thermal_forecast_case(seed=7)
    result = replay_case(case, "smart", "replay", seed=7)
    assert result.forecast_predictions, "forecast monitor should reach READY at least once in this fixture"
    assert any(p["anomalous"] for p in result.forecast_predictions), "ramp should trip a predictive crossing candidate"


def test_replay_case_disk_forecast_algorithm_runs_without_production_wiring_claim():
    case = disk_forecast_case(seed=7)
    result = replay_case(case, "smart", "replay", seed=7)
    assert "disabled in production config" in case.description


def test_replay_case_missing_data_never_fabricates_a_verdict():
    case = missing_data_case(seed=7)
    result = replay_case(case, "smart", "replay", seed=7)
    assert result.data_status_counts  # some ticks recorded; gap ticks should show up as non-ready statuses.
    ready = result.data_status_counts.get("ready", 0)
    assert ready < result.ticks_evaluated, "the data outage window must show up as non-READY, not silently skipped"


def test_replay_worker_restart_does_not_close_during_gap_or_on_stale_resume():
    result = replay_worker_restart()
    assert result.phase_before_gap == "firing"
    assert not result.closed_during_gap
    assert not result.closed_on_stale_resume_alone
    assert result.phase_after_fresh_normal == "normal"
    assert result.synthetic is True

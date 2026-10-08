"""Deterministic, chronologically-sound replay harness (Task 12).

This module drives Task 3/4/5's real pure algorithm functions
(``aiops_its.detection.smart.seasonal.evaluate_anomaly`` /
``...forecast.evaluate_forecast`` / ``...outlier.evaluate_outliers``) and
Task 6's real pure lifecycle state machine
(``aiops_its.detection.smart.lifecycle.new_alarm`` / ``advance_alarm``)
tick-by-tick over a synthetic, in-process ``Series`` history. It is *not* a
second, parallel statistical reimplementation, and it never reuses
``aiops_its.benchmarks.its.series.SeriesStore`` -- that store only answers
*instant*-vector selector queries (one value per series, "now"), which is
the wrong shape for a `query_range`-style history replay and must never be
mistaken for one.

Every ``ReplayResult`` carries ``synthetic=True`` and a ``provenance``
string: this is simulated telemetry, not real device history (design doc
section 10's "algorithm replay evidence" tier -- see the package docstring).

Chronological integrity (the red test in
``tests/unit/benchmarks/test_smart_alerting.py::
test_future_fault_is_not_training_data``) is enforced by three small, pure
helpers that the rest of this module -- and the CLI's calibration step --
are built strictly on top of:

- ``chronological_split``: splits by timestamp only, never by index/shuffle.
- ``inject_fault``: returns a *new* tuple, never mutates its input.
- ``calibrate``: a deterministic function of ``(train, validation)`` only --
  it must never see, and therefore can never be changed by, anything in the
  test split.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import math
import random
import statistics
from typing import Literal, Mapping, Sequence

from aiops_its.detection.smart.config import AnomalySpec, ForecastSpec, OutlierSpec, parse_monitor
from aiops_its.detection.smart.forecast import evaluate_forecast, fit_forecast
from aiops_its.detection.smart.lifecycle import AlarmState, advance_alarm, new_alarm
from aiops_its.detection.smart.models import (
    AlarmPhase,
    DataStatus,
    EvaluationContext,
    EvaluationResult,
    Sample,
    Series,
    SeriesKey,
)
from aiops_its.detection.smart.outlier import evaluate_outliers
from aiops_its.detection.smart.seasonal import evaluate_anomaly
from aiops_its.detection.smart.service import derive_observation_id

__all__ = [
    "SYNTHETIC_PROVENANCE",
    "Split",
    "chronological_split",
    "inject_fault",
    "calibrate",
    "ReplayCase",
    "ReplayResult",
    "replay_case",
    "replay_worker_restart",
    "WorkerRestartResult",
    "camera_seasonal_case",
    "latency_peer_case",
    "thermal_forecast_case",
    "disk_forecast_case",
    "missing_data_case",
    "default_cases",
]

#: Stamped on every ReplayResult. Never claim this is real telemetry.
SYNTHETIC_PROVENANCE = "synthetic-replay:v1 (generated in-process; not real device history)"

_STATIC_MONITOR_ID = "static-baseline-comparator"
_STATIC_SENSITIVITY = 3.0  # same robust-sigma multiple as the smart defaults, for a fair comparison.


# ---------------------------------------------------------------------------
# Chronological split / fault injection / calibration (the leakage contract)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Split:
    train: tuple[Sample, ...]
    validation: tuple[Sample, ...]
    test: tuple[Sample, ...]


def chronological_split(samples: Sequence[Sample], train_end: float, validation_end: float) -> Split:
    """Split ``samples`` strictly by timestamp: train < train_end <= validation < validation_end <= test.

    Never reorders by anything but timestamp; never peeks at values.
    """

    if validation_end < train_end:
        raise ValueError(f"chronological_split: validation_end ({validation_end!r}) < train_end ({train_end!r})")
    ordered = tuple(sorted(samples, key=lambda sample: sample.timestamp))
    train = tuple(sample for sample in ordered if sample.timestamp < train_end)
    validation = tuple(sample for sample in ordered if train_end <= sample.timestamp < validation_end)
    test = tuple(sample for sample in ordered if sample.timestamp >= validation_end)
    return Split(train, validation, test)


def inject_fault(
    samples: Sequence[Sample], at: float, *, magnitude: float = 10.0, duration: float = 300.0
) -> tuple[Sample, ...]:
    """Return a NEW tuple with an additive fault applied to points in [at, at + duration).

    Never mutates ``samples``; the input sequence/tuple is left untouched
    (``Sample`` is frozen, so this always builds fresh instances).
    """

    return tuple(
        Sample(sample.timestamp, sample.value + magnitude) if at <= sample.timestamp < at + duration else sample
        for sample in samples
    )


def calibrate(train: Sequence[Sample], validation: Sequence[Sample]) -> dict[str, object]:
    """Deterministic calibration metadata from ``train``/``validation`` ONLY.

    Same ``(train, validation)`` in -> byte-identical output out; nothing
    about ``test`` (or anything injected only into ``test``) can ever reach
    this function's result -- that is exactly what
    ``test_future_fault_is_not_training_data`` asserts.

    Used both to fit the static/baseline comparator's flat band (this *is*
    its whole policy) and to report the smart monitors' validation-split
    coverage (their structural policy -- sensitivity, seasonality,
    persistence -- is the pilot's already-committed design-doc default, not
    re-fit here; see ``replay_case``'s docstring for why that is a disclosed
    simplification, not a hidden one).
    """

    values = [sample.value for sample in train]
    if values:
        baseline = statistics.median(values)
        mad = statistics.median(abs(value - baseline) for value in values)
        scale = max(1.4826 * mad, 1e-9)
    else:
        baseline, scale = 0.0, 1.0
    lower = baseline - _STATIC_SENSITIVITY * scale
    upper = baseline + _STATIC_SENSITIVITY * scale

    validation_values = [sample.value for sample in validation]
    if validation_values:
        covered = sum(1 for value in validation_values if lower <= value <= upper)
        validation_coverage = covered / len(validation_values)
    else:
        validation_coverage = None

    return {
        "baseline": baseline,
        "scale": scale,
        "lower": lower,
        "upper": upper,
        "sensitivity": _STATIC_SENSITIVITY,
        "train_n": len(train),
        "validation_n": len(validation),
        "validation_coverage": validation_coverage,
    }


# ---------------------------------------------------------------------------
# Replay cases and results
# ---------------------------------------------------------------------------

Kind = Literal["anomaly", "forecast", "outlier"]
Detector = Literal["smart", "static"]


@dataclass(frozen=True)
class ReplayCase:
    """A self-contained synthetic scenario: raw stream + ground truth + split boundaries.

    Both detectors (``smart``/``static``) are replayed against the exact
    same ``samples``/``peers``/``fault_windows`` -- no detector-specific
    topology or injected-fault advantage.
    """

    case_id: str
    kind: Kind
    samples: tuple[Sample, ...]
    train_end: float
    validation_end: float
    fault_windows: tuple[tuple[float, float], ...] = ()
    spec_overrides: Mapping[str, object] = field(default_factory=dict)
    peers: Mapping[str, tuple[Sample, ...]] = field(default_factory=dict)
    peer_metadata: Mapping[str, Mapping[str, str]] = field(default_factory=dict)
    tick_seconds: float = 60.0
    description: str = ""


@dataclass
class ReplayResult:
    case_id: str
    kind: Kind
    detector: Detector
    seed: int
    mode: str
    fault_windows: tuple[tuple[float, float], ...]
    firing_events: tuple[float, ...]
    cleared_events: tuple[float, ...]
    ticks_evaluated: int
    duration_seconds: float
    data_status_counts: dict[str, int]
    forecast_predictions: tuple[dict[str, object], ...] = ()
    calibration: dict[str, object] | None = None
    synthetic: bool = True
    provenance: str = SYNTHETIC_PROVENANCE
    detail: dict[str, object] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Spec builders (pilot defaults, matching config/its_smart_monitors.yaml)
# ---------------------------------------------------------------------------


def _anomaly_spec(overrides: Mapping[str, object]) -> AnomalySpec:
    body: dict[str, object] = {
        "kind": "anomaly",
        "monitor_id": "replay-camera-bitrate-seasonal-anomaly",
        "enabled": True,
        "mode": "alert",
        "source_id": "vietops-local",
        "segment": "simulator",
        "environment": "pilot",
        "application_id": "its-traffic-network",
        "entity_label": "device_id",
        "expression": "its_camera_bitrate_kbps",
        "value_type": "gauge",
        "unit": "kbps",
        "direction": "below",
        "resolution_floor": 50,
        "evaluation_interval_seconds": 3600,
        "timezone": "UTC",
        "min_coverage_ratio": 0.8,
        "persistence_evaluations": 3,
        "recovery_evaluations": 5,
        "algorithm": "seasonal_robust",
        "seasonality": "weekly",
        "slot_minutes": 60,
        "sensitivity": 3.0,
        "retention_days": 21,
    }
    body.update(overrides)
    return parse_monitor(body)


def _forecast_spec(overrides: Mapping[str, object]) -> ForecastSpec:
    body: dict[str, object] = {
        "kind": "forecast",
        "monitor_id": "replay-cabinet-thermal-forecast",
        "enabled": True,
        "mode": "alert",
        "source_id": "vietops-local",
        "segment": "simulator",
        "environment": "pilot",
        "application_id": "its-traffic-network",
        "entity_label": "cabinet_id",
        "expression": "its_cabinet_temperature_celsius",
        "value_type": "gauge",
        "unit": "celsius",
        "direction": "above",
        "resolution_floor": 0.1,
        "evaluation_interval_seconds": 60,
        "timezone": "UTC",
        "min_coverage_ratio": 0.8,
        "persistence_evaluations": 3,
        "recovery_evaluations": 5,
        "algorithm": "robust_linear",
        "metric_family": "thermal",
        "limit": 70.0,
        "limit_source": "replay fixture",
        "fit_window_seconds": 1800,
        "horizon_seconds": 600,
        "hindcast_min_coverage_ratio": 0.8,
    }
    body.update(overrides)
    return parse_monitor(body)


def _outlier_spec(overrides: Mapping[str, object]) -> OutlierSpec:
    body: dict[str, object] = {
        "kind": "outlier",
        "monitor_id": "replay-camera-rtsp-latency-outlier",
        "enabled": True,
        "mode": "alert",
        "source_id": "vietops-local",
        "segment": "simulator",
        "environment": "pilot",
        "application_id": "its-traffic-network",
        "entity_label": "device_id",
        "expression": "its_camera_rtsp_latency_seconds",
        "value_type": "gauge",
        "unit": "seconds",
        "direction": "above",
        "resolution_floor": 0.005,
        "evaluation_interval_seconds": 60,
        "timezone": "UTC",
        "min_coverage_ratio": 0.8,
        "persistence_evaluations": 3,
        "recovery_evaluations": 5,
        "algorithm": "peer_mad",
        "group_fields": ("source_id", "segment", "environment", "probe_semantics"),
        "probe_semantics": "rtsp_options_response",
        "sensitivity": 3.0,
        "min_peers": 4,
        "window_seconds": 300,
    }
    body.update(overrides)
    return parse_monitor(body)


def _series_from(samples: Sequence[Sample], entity_id: str, spec, metadata: Mapping[str, str] | None = None) -> Series:
    key = SeriesKey(spec.source_id, spec.segment, spec.environment, spec.application_id, spec.expression, entity_id, ())
    meta = {"probe_semantics": getattr(spec, "probe_semantics", "n/a")}
    if metadata:
        meta.update(metadata)
    observed_at = samples[-1].timestamp if samples else None
    return Series(key, tuple(samples), spec.unit, observed_at, meta)


def _ticks(case: ReplayCase) -> list[float]:
    """The full evaluation grid from ``train_end`` to the last sample, on ``tick_seconds`` steps.

    Deliberately NOT just "every timestamp present in ``case.samples``": a
    data-outage window removes samples entirely, and the worker would still
    poll (and get nothing back) at those ticks -- a missing-data scenario
    that skipped those ticks would never actually exercise the
    INSUFFICIENT_DATA path it is supposed to test.
    """

    if not case.samples:
        return []
    last = max(sample.timestamp for sample in case.samples)
    step = case.tick_seconds
    count = int(round((last - case.train_end) / step))
    return [case.train_end + i * step for i in range(count + 1) if case.train_end + i * step <= last + 1e-6]


def _static_result(
    spec_like_monitor_id: str,
    config_version: str,
    key: SeriesKey,
    evaluated_at: float,
    value: float | None,
    calibration: Mapping[str, object],
) -> EvaluationResult:
    if value is None:
        return EvaluationResult(key, spec_like_monitor_id, config_version, "static-v1", evaluated_at, DataStatus.INSUFFICIENT_DATA, None, "no observation at this tick", {})
    lower, upper = float(calibration["lower"]), float(calibration["upper"])
    anomalous = value < lower or value > upper
    return EvaluationResult(
        key,
        spec_like_monitor_id,
        config_version,
        "static-v1",
        evaluated_at,
        DataStatus.READY,
        anomalous,
        f"static band check: {value!r} vs [{lower!r}, {upper!r}]",
        {"baseline": calibration["baseline"], "lower": lower, "upper": upper, "score": (value - calibration["baseline"]) / calibration["scale"]},
    )


def _drive_lifecycle(
    results: list[EvaluationResult], series_by_tick: list[Series], mode: str
) -> tuple[tuple[float, ...], tuple[float, ...], dict[str, int]]:
    state: AlarmState | None = None
    firing: list[float] = []
    cleared: list[float] = []
    counts: dict[str, int] = {}
    for result, series in zip(results, series_by_tick):
        counts[result.data_status.value] = counts.get(result.data_status.value, 0) + 1
        observation_id = derive_observation_id(series)
        if state is None:
            state = new_alarm(result, mode)
            if state.phase == AlarmPhase.FIRING:
                firing.append(result.evaluated_at)
            continue
        previous_phase = state.phase
        state = advance_alarm(state, result, observation_id=observation_id, mode=mode)
        if previous_phase != AlarmPhase.FIRING and state.phase == AlarmPhase.FIRING:
            firing.append(result.evaluated_at)
        elif previous_phase == AlarmPhase.FIRING and state.phase != AlarmPhase.FIRING:
            cleared.append(result.evaluated_at)
    return tuple(firing), tuple(cleared), counts


# ---------------------------------------------------------------------------
# Per-kind engines
# ---------------------------------------------------------------------------


def _run_anomaly(case: ReplayCase, detector: Detector, seed: int, mode: str) -> ReplayResult:
    spec = _anomaly_spec(case.spec_overrides)
    split = chronological_split(case.samples, case.train_end, case.validation_end)
    calibration = calibrate(split.train, split.validation) if detector == "static" else None

    entity_id = "replay-entity"
    results: list[EvaluationResult] = []
    series_by_tick: list[Series] = []
    for t in _ticks(case):
        history = tuple(sample for sample in case.samples if sample.timestamp <= t)
        series = _series_from(history, entity_id, spec)
        series_by_tick.append(series)
        ctx = EvaluationContext(t, t, ())
        if detector == "smart":
            results.append(evaluate_anomaly(spec, series, ctx))
        else:
            value = next((sample.value for sample in history if sample.timestamp == t), None)
            results.append(_static_result(_STATIC_MONITOR_ID, "static-v1", series.key, t, value, calibration))

    mode_name = "alert"
    firing, cleared, counts = _drive_lifecycle(results, series_by_tick, mode_name)
    ticks = _ticks(case)
    duration = (ticks[-1] - ticks[0]) if len(ticks) > 1 else 0.0
    return ReplayResult(
        case.case_id, case.kind, detector, seed, mode, case.fault_windows, firing, cleared, len(results), duration, counts,
        calibration=calibration,
    )


def _run_forecast(case: ReplayCase, detector: Detector, seed: int, mode: str) -> ReplayResult:
    spec = _forecast_spec(case.spec_overrides)
    split = chronological_split(case.samples, case.train_end, case.validation_end)
    calibration = calibrate(split.train, split.validation)

    entity_id = "replay-cabinet"
    results: list[EvaluationResult] = []
    series_by_tick: list[Series] = []
    predictions: list[dict[str, object]] = []
    for t in _ticks(case):
        history = tuple(sample for sample in case.samples if sample.timestamp <= t)
        series = _series_from(history, entity_id, spec)
        series_by_tick.append(series)
        ctx = EvaluationContext(t, t, ())
        if detector == "smart":
            result = evaluate_forecast(spec, series, ctx)
            results.append(result)
            if result.data_status == DataStatus.READY:
                predictions.append(
                    {
                        "t": t,
                        "central_eta_seconds": result.details.get("central_eta_seconds"),
                        "bound_eta_seconds": result.details.get("eta_seconds"),
                        "observed": result.details.get("observed"),
                        "anomalous": bool(result.anomalous),
                    }
                )
        else:
            # Static baseline: the same predict_linear()-style rule already
            # used by infra/local/prometheus/its_rules.yml -- a plain
            # least-squares extrapolation with no hindcast quality gate.
            window_start = t - spec.fit_window_seconds
            points = [(sample.timestamp, sample.value) for sample in history if window_start <= sample.timestamp <= t]
            fit = fit_forecast(points, spec.horizon_seconds, floor=float("inf"), fit_window_seconds=spec.fit_window_seconds, step_seconds=float(spec.evaluation_interval_seconds))
            value = next((sample.value for sample in history if sample.timestamp == t), None)
            prediction_is_finite = math.isfinite(fit.prediction_at_horizon)
            anomalous = (fit.prediction_at_horizon >= spec.limit) if (value is not None and prediction_is_finite) else None
            data_status = DataStatus.READY if value is not None else DataStatus.INSUFFICIENT_DATA
            results.append(
                EvaluationResult(
                    series.key, _STATIC_MONITOR_ID, "static-v1", "static-linear-v1", t, data_status, anomalous,
                    "static predict_linear vs limit", {"prediction_at_horizon": fit.prediction_at_horizon, "limit": spec.limit},
                )
            )
            if value is not None:
                predictions.append(
                    {"t": t, "prediction_at_horizon": fit.prediction_at_horizon, "observed": value, "anomalous": bool(anomalous)}
                )

    firing, cleared, counts = _drive_lifecycle(results, series_by_tick, "alert")
    ticks = _ticks(case)
    duration = (ticks[-1] - ticks[0]) if len(ticks) > 1 else 0.0
    return ReplayResult(
        case.case_id, case.kind, detector, seed, mode, case.fault_windows, firing, cleared, len(results), duration, counts,
        forecast_predictions=tuple(predictions), calibration=calibration,
    )


def _run_outlier(case: ReplayCase, detector: Detector, seed: int, mode: str) -> ReplayResult:
    spec = _outlier_spec(case.spec_overrides)
    split = chronological_split(case.samples, case.train_end, case.validation_end)
    calibration = calibrate(split.train, split.validation)

    target_id = "CAM-target"
    all_entities = {target_id: case.samples, **case.peers}

    results: list[EvaluationResult] = []
    series_by_tick: list[Series] = []
    for t in _ticks(case):
        if detector == "smart":
            peer_series = []
            for entity_id, samples in all_entities.items():
                history = tuple(sample for sample in samples if sample.timestamp <= t)
                peer_series.append(_series_from(history, entity_id, spec, case.peer_metadata.get(entity_id)))
            ctx = EvaluationContext(t, t, ())
            tick_results = evaluate_outliers(spec, tuple(peer_series), ctx)
            target_index = list(all_entities).index(target_id)
            results.append(tick_results[target_index])
            series_by_tick.append(peer_series[target_index])
        else:
            history = tuple(sample for sample in case.samples if sample.timestamp <= t)
            series = _series_from(history, target_id, spec)
            series_by_tick.append(series)
            value = next((sample.value for sample in history if sample.timestamp == t), None)
            results.append(_static_result(_STATIC_MONITOR_ID, "static-v1", series.key, t, value, calibration))

    firing, cleared, counts = _drive_lifecycle(results, series_by_tick, "alert")
    ticks = _ticks(case)
    duration = (ticks[-1] - ticks[0]) if len(ticks) > 1 else 0.0
    return ReplayResult(
        case.case_id, case.kind, detector, seed, mode, case.fault_windows, firing, cleared, len(results), duration, counts,
        calibration=calibration,
    )


def replay_case(case: ReplayCase, detector: Detector, mode: str, seed: int) -> ReplayResult:
    """Replay ``case`` against ``detector`` ("smart" or "static").

    ``mode`` is recorded for provenance/CLI bookkeeping only; this function
    always replays synthetic in-process data (see package docstring for the
    replay/live/operational evidence-level distinction) -- ``mode="live"``
    is not supported here; use the CLI's separate live harness for that.

    Dispatches by ``case.kind`` to the matching Task 3/4/5 real algorithm
    (``evaluate_anomaly``/``evaluate_forecast``/``evaluate_outliers``),
    called once per synthetic tick with a truncated ``Series`` containing
    only samples at-or-before that tick (never future data), then threads
    every tick's ``EvaluationResult`` through Task 6's real
    ``lifecycle.new_alarm``/``advance_alarm`` so persistence/recovery
    streak behavior is exactly the production state machine, not a replay
    shortcut.
    """

    if mode not in ("replay",):
        raise ValueError(f"replay_case only supports mode='replay' (synthetic in-process replay), got {mode!r}")
    if case.kind == "anomaly":
        return _run_anomaly(case, detector, seed, mode)
    if case.kind == "forecast":
        return _run_forecast(case, detector, seed, mode)
    if case.kind == "outlier":
        return _run_outlier(case, detector, seed, mode)
    raise ValueError(f"replay_case: unknown case kind {case.kind!r}")  # pragma: no cover


# ---------------------------------------------------------------------------
# Worker-restart / persistence-crossing lifecycle replay (Task 6, pure)
# ---------------------------------------------------------------------------


@dataclass
class WorkerRestartResult:
    phase_before_gap: str
    phase_after_gap: str
    phase_after_resume_without_fresh_normal: str
    phase_after_fresh_normal: str
    closed_during_gap: bool
    closed_on_stale_resume_alone: bool
    synthetic: bool = True
    provenance: str = SYNTHETIC_PROVENANCE


def replay_worker_restart(spec_overrides: Mapping[str, object] | None = None) -> WorkerRestartResult:
    """Replay a worker-stop/restart against an already-FIRING alarm.

    Uses Task 6's real, pure ``lifecycle`` functions directly (no real
    worker process or database -- those functions are pure, per Task 6's
    own docstring, so this is a faithful replay of their logic, not a
    simplification of it). Scenario:

    1. Drive a monitor anomalous long enough to reach FIRING.
    2. "Worker down": no observations are applied for a stretch (this
       function simply does not call ``advance_alarm`` during the gap --
       exactly what a stopped worker looks like from the state's point of
       view). Assert the alarm does NOT clear just because of the gap.
    3. "Worker restarts" and resumes polling, but the first resumed sample
       is stale raw telemetry that still reads anomalous: it must not count
       as recovery evidence, and the alarm must still be FIRING/RECOVERING,
       never silently closed.
    4. Only after enough consecutive genuinely-fresh NORMAL observations
       (``recovery_evaluations``) does the alarm return to NORMAL.
    """

    spec = _anomaly_spec({**{"persistence_evaluations": 3, "recovery_evaluations": 3}, **(spec_overrides or {})})
    key = SeriesKey(spec.source_id, spec.segment, spec.environment, spec.application_id, spec.expression, "restart-entity", ())

    def result_at(t: float, anomalous: bool) -> EvaluationResult:
        return EvaluationResult(key, spec.monitor_id, spec.config_version, "test-v1", t, DataStatus.READY, anomalous, "replay", {})

    t = 0.0
    state = new_alarm(result_at(t, True), "alert")
    for _ in range(spec.persistence_evaluations):
        t += 60.0
        state = advance_alarm(state, result_at(t, True), observation_id=f"obs:{t:020.6f}", mode="alert", persistence_evaluations=spec.persistence_evaluations, recovery_evaluations=spec.recovery_evaluations)
    if state.phase != AlarmPhase.FIRING:
        raise RuntimeError(f"replay_worker_restart: setup did not reach FIRING (got {state.phase!r}); adjust spec_overrides")
    phase_before_gap = state.phase.value

    # Worker down: no advance_alarm calls at all for several would-be ticks.
    phase_after_gap = state.phase.value  # unchanged by definition -- nothing advanced it.
    closed_during_gap = state.phase != AlarmPhase.FIRING

    # Worker restarts; first resumed sample is stale/still-anomalous raw telemetry.
    t += 600.0
    state = advance_alarm(state, result_at(t, True), observation_id=f"obs:{t:020.6f}", mode="alert", persistence_evaluations=spec.persistence_evaluations, recovery_evaluations=spec.recovery_evaluations)
    phase_after_resume_without_fresh_normal = state.phase.value
    closed_on_stale_resume_alone = state.phase == AlarmPhase.NORMAL

    # Now genuinely fresh normal evidence, enough consecutive ticks to clear.
    for _ in range(spec.recovery_evaluations + 1):
        t += 60.0
        state = advance_alarm(state, result_at(t, False), observation_id=f"obs:{t:020.6f}", mode="alert", persistence_evaluations=spec.persistence_evaluations, recovery_evaluations=spec.recovery_evaluations)
    phase_after_fresh_normal = state.phase.value

    return WorkerRestartResult(
        phase_before_gap, phase_after_gap, phase_after_resume_without_fresh_normal, phase_after_fresh_normal,
        closed_during_gap, closed_on_stale_resume_alone,
    )


# ---------------------------------------------------------------------------
# Synthetic scenario generators
# ---------------------------------------------------------------------------


def _rng(seed: int) -> random.Random:
    return random.Random(seed)


def camera_seasonal_case(seed: int = 7) -> ReplayCase:
    """Camera bitrate with day/night/weekend pattern + an injected drop fault."""

    rng = _rng(seed)
    step = 3600.0
    n_days = 28  # 4 weeks: 3 train + 1 test, hourly resolution.
    samples: list[Sample] = []
    t0 = 1_700_000_000.0  # arbitrary fixed epoch so weekday math is deterministic.
    for i in range(n_days * 24):
        t = t0 + i * step
        hour = i % 24
        weekday = (i // 24) % 7
        is_weekend = weekday >= 5
        is_day = 6 <= hour < 22
        base = 4000.0 if is_day else 1500.0
        if is_weekend:
            base *= 0.6
        value = base + rng.uniform(-80.0, 80.0)
        samples.append(Sample(t, value))

    train_end = t0 + 21 * 24 * step
    validation_end = t0 + 24 * 24 * step
    fault_at = t0 + 26 * 24 * step  # inside the test split only.
    faulted = inject_fault(tuple(samples), fault_at, magnitude=-3500.0, duration=3 * step)
    return ReplayCase(
        "camera-seasonal-daynight-weekend", "anomaly", faulted, train_end, validation_end,
        fault_windows=((fault_at, fault_at + 3 * step),), tick_seconds=step,
        description="camera bitrate day/night + weekend pattern, injected drop fault in the test split",
    )


def latency_peer_case(seed: int = 7) -> ReplayCase:
    """Four peer cameras with similar RTSP latency; one peer develops a lasting offset fault."""

    rng = _rng(seed)
    step = 60.0
    n_ticks = 600
    t0 = 1_700_000_000.0
    target = [Sample(t0 + i * step, 0.02 + rng.uniform(-0.003, 0.003)) for i in range(n_ticks)]
    peers = {
        f"CAM-peer-{j}": tuple(Sample(t0 + i * step, 0.02 + rng.uniform(-0.003, 0.003)) for i in range(n_ticks))
        for j in range(3)
    }
    train_end = t0 + 300 * step
    validation_end = t0 + 420 * step
    fault_at = t0 + 500 * step
    faulted_target = inject_fault(tuple(target), fault_at, magnitude=0.25, duration=60 * step)
    metadata = {entity: {"model": "test-camera", "site": "pilot", "device_type": "camera"} for entity in (["CAM-target"] + list(peers))}
    return ReplayCase(
        "camera-rtsp-latency-peer-outlier", "outlier", faulted_target, train_end, validation_end,
        fault_windows=((fault_at, fault_at + 60 * step),), peers=peers, peer_metadata=metadata, tick_seconds=step,
        description="one camera's RTSP latency drifts away from its peer group in the test split",
    )


def thermal_forecast_case(seed: int = 7) -> ReplayCase:
    """Cabinet thermal ramp -> spike -> recovery, built to exercise the forecast crossing/ETA.

    Uses a 300s tick (vs. the pilot's 60s default, overridden via
    ``spec_overrides``) purely to keep the number of ``fit_forecast``
    rolling-origin hindcast fits (and therefore test wall-clock time) small
    -- ``MIN_HINDCAST_ORIGINS=20`` origins are still comfortably available;
    the *shape* of the scenario (calm history, ramp crossing the limit,
    recovery) is unaffected by the sampling cadence.
    """

    rng = _rng(seed)
    step = 300.0
    t0 = 1_700_000_000.0
    history_ticks = 35  # comfortably covers the 20-origin hindcast floor with margin.
    ramp_ticks = 8  # ~40 min ramp after train_end.
    recovery_ticks = 6
    samples: list[Sample] = []
    for i in range(history_ticks):
        samples.append(Sample(t0 + i * step, 42.0 + rng.uniform(-0.2, 0.2)))
    train_end = t0 + history_ticks * step
    for i in range(ramp_ticks):
        t = train_end + i * step
        value = 42.0 + i * (34.0 / ramp_ticks) + rng.uniform(-0.1, 0.1)  # ramps toward ~76C, crossing the 70C limit.
        samples.append(Sample(t, value))
    ramp_end = train_end + ramp_ticks * step
    for i in range(recovery_ticks):
        t = ramp_end + i * step
        value = max(45.0, 76.0 - i * (31.0 / recovery_ticks)) + rng.uniform(-0.1, 0.1)
        samples.append(Sample(t, value))
    validation_end = train_end + 3 * step
    fault_windows = ((ramp_end - 3 * step, ramp_end + 2 * step),)  # near the limit-crossing region.
    return ReplayCase(
        "cabinet-thermal-ramp-spike-recovery", "forecast", tuple(samples), train_end, validation_end,
        fault_windows=fault_windows, tick_seconds=step,
        spec_overrides={"evaluation_interval_seconds": int(step)},
        description="cabinet thermal ramp crossing the 70C limit, then recovering",
    )


def disk_forecast_case(seed: int = 7) -> ReplayCase:
    """Synthetic disk-free-space-like series: fill trend then a cleanup discontinuity.

    Replays the forecast *algorithm* only (robust_linear + discontinuity
    guard); the storage monitor itself stays disabled in production config
    per Task 1 (config/its_smart_monitors.yaml's storage-capacity-forecast,
    enabled=false) -- this case never claims that wiring is active.
    """

    rng = _rng(seed)
    step = 300.0  # see thermal_forecast_case's docstring: keeps hindcast fit count small, not the scenario shape.
    t0 = 1_700_000_000.0
    history_ticks = 35
    fill_ticks = 10
    samples: list[Sample] = []
    capacity = 100.0
    for i in range(history_ticks):
        samples.append(Sample(t0 + i * step, capacity - i * 0.05 + rng.uniform(-0.05, 0.05)))
    train_end = t0 + history_ticks * step
    free = samples[-1].value
    for i in range(fill_ticks):
        t = train_end + i * step
        free -= 0.4
        samples.append(Sample(t, free + rng.uniform(-0.05, 0.05)))
    cleanup_at = train_end + fill_ticks * step
    # Cleanup: a sudden jump back up (discontinuity the forecast must flag, not smooth over).
    samples.append(Sample(cleanup_at, free + 40.0))
    for i in range(1, 6):
        samples.append(Sample(cleanup_at + i * step, free + 40.0 - i * 0.1 + rng.uniform(-0.05, 0.05)))
    validation_end = train_end + 3 * step
    return ReplayCase(
        "disk-fill-then-cleanup-algorithm-only", "forecast", tuple(samples), train_end, validation_end,
        fault_windows=((train_end + max(fill_ticks - 4, 0) * step, cleanup_at),),
        spec_overrides={
            "monitor_id": "replay-storage-forecast",
            "entity_label": "mount_id",
            "expression": "its_storage_free_bytes",
            "unit": "percent",
            "direction": "below",
            "metric_family": "storage",
            "volume_labels": ("mount",),
            "limit": 5.0,
            "resolution_floor": 0.05,
            "fit_window_seconds": 1800,
            "horizon_seconds": 600,
            "evaluation_interval_seconds": int(step),
        },
        tick_seconds=step,
        description="synthetic disk-free-percent fill trend + cleanup discontinuity (algorithm-only replay; "
        "storage monitor itself remains disabled in production config per Task 1)",
    )


def missing_data_case(seed: int = 7) -> ReplayCase:
    """Camera seasonal case with a data outage window; must never score as a false anomaly."""

    base = camera_seasonal_case(seed)
    gap_start = base.train_end + 10 * base.tick_seconds
    gap_end = gap_start + 5 * base.tick_seconds
    kept = tuple(sample for sample in base.samples if not (gap_start <= sample.timestamp < gap_end))
    return ReplayCase(
        "camera-seasonal-missing-data-gap", base.kind, kept, base.train_end, base.validation_end,
        fault_windows=base.fault_windows, tick_seconds=base.tick_seconds,
        description="same camera seasonal stream with a 5-tick data outage; must report INSUFFICIENT_DATA, "
        "never a fabricated anomalous/normal verdict",
    )


def default_cases(seed: int = 7) -> tuple[ReplayCase, ...]:
    """The fixed scenario set replayed by the CLI for every seed."""

    return (
        camera_seasonal_case(seed),
        latency_peer_case(seed),
        thermal_forecast_case(seed),
        disk_forecast_case(seed),
        missing_data_case(seed),
    )

"""Seasonal robust baseline and rolling-basic cold-start diagnostics (Task 3).

Pure statistical algorithms only — no Prometheus I/O, no database, and no
alarm-lifecycle/persistence-streak state. ``evaluate_anomaly`` is called once
per evaluation tick by Task 6's lifecycle state machine, which owns
persistence-streak counting and phase transitions; this module only ever
reports "is this observation inside/outside its expected behavior range",
never "has it been outside for N consecutive ticks".

v1 implements exactly two plainly named algorithms (design doc section 5):

- ``seasonal_robust``: a slot-specific median/MAD baseline, where a slot is a
  recurring calendar bucket (time-of-day for ``daily`` seasonality,
  weekday+time-of-day for ``weekly``) in the monitor's configured timezone.
- ``rolling_basic``: a past-only rolling median/MAD baseline with no calendar
  awareness, for monitors with no stable daily/weekly shape.

Neither algorithm is SARIMA or any vendor-branded detector, and neither
claims statistical-confidence/prediction-interval coverage guarantees; the
band reported in ``EvaluationResult.details`` is described as an "expected
behavior range" until Task 12's replay validates empirical coverage.
"""

from __future__ import annotations

from datetime import datetime, timezone as dt_timezone
from typing import Mapping, Sequence
from zoneinfo import ZoneInfo

import numpy as np

from k8s_incident_agent.detection.smart.config import AnomalySpec
from k8s_incident_agent.detection.smart.models import DataStatus, EvaluationContext, EvaluationResult, Series
from k8s_incident_agent.detection.smart.series import align_samples

__all__ = ["seasonal_slot", "evaluate_anomaly"]

# Robust-scale conversion factor: for normally distributed data, MAD * this
# constant estimates the standard deviation (design doc section 5 formula).
_MAD_TO_SIGMA = 1.4826

# Minimum number of distinct historical calendar cycles (weeks for weekly
# seasonality, days for daily) that must contribute a value to a slot before
# its baseline is trusted. Mirrors config.py's _MIN_RETENTION_DAYS floor
# (three full cycles), applied per-slot rather than to the whole series.
_MIN_SLOT_CYCLES = 3

_MINUTES_PER_DAY = 24 * 60


def _local_datetime(timestamp: float, timezone: str) -> datetime:
    tz = ZoneInfo(timezone)
    return datetime.fromtimestamp(timestamp, tz=dt_timezone.utc).astimezone(tz)


def _slot_and_cycle(timestamp: float, timezone: str, seasonality: str, slot_minutes: int) -> tuple[int, int]:
    """Return (slot_index, cycle_key) for ``timestamp`` in local calendar time.

    ``cycle_key`` identifies the distinct recurrence of this slot (a calendar
    day for ``daily``, a calendar week for ``weekly``) so callers can count
    how many *complete calendar cycles* — not how many raw samples — back a
    slot's baseline.
    """

    local = _local_datetime(timestamp, timezone)
    time_of_day_minutes = local.hour * 60 + local.minute
    slots_per_day = _MINUTES_PER_DAY // slot_minutes
    time_slot = min(time_of_day_minutes // slot_minutes, slots_per_day - 1)

    if seasonality == "daily":
        return time_slot, local.toordinal()
    if seasonality == "weekly":
        weekday = local.weekday()  # Monday=0 .. Sunday=6, per Python's convention.
        slot = weekday * slots_per_day + time_slot
        # Same-weekday dates always fall exactly `7 * k` days apart, so
        # floor-dividing the ordinal day by 7 is a stable per-week cycle id
        # for every timestamp that maps to this slot.
        return slot, local.toordinal() // 7
    raise ValueError(f"unknown seasonality {seasonality!r}; expected 'daily' or 'weekly'")


def seasonal_slot(timestamp: float, timezone: str, seasonality: str, slot_minutes: int = 15) -> int:
    """Map a UTC epoch-second timestamp to a recurring calendar slot index.

    Slot identity follows the local calendar day/time in ``timezone``, not a
    raw count of elapsed samples: two timestamps map to the same slot iff
    they share the same local time-of-day bucket (and, for ``weekly``
    seasonality, the same local weekday).
    """

    slot, _cycle = _slot_and_cycle(timestamp, timezone, seasonality, slot_minutes)
    return slot


def _in_any_window(timestamp: float, windows: Sequence[tuple[float, float]]) -> bool:
    return any(start <= timestamp < end for start, end in windows)


def _band(
    train_values: Sequence[float], resolution_floor: float, sensitivity: float
) -> tuple[float, float, float, float]:
    """Return (baseline, lower, upper, scale) from a robust median/MAD fit.

    ``scale`` is the robust-sigma estimate (floored at ``resolution_floor``)
    used both for the band width and for the signed score; all residuals in
    ``train_values`` contribute to it directly (never a reduced per-cycle
    summary such as one median per week).
    """

    values = np.asarray(train_values, dtype=float)
    baseline = float(np.median(values))
    mad = float(np.median(np.abs(values - baseline)))
    scale = max(_MAD_TO_SIGMA * mad, resolution_floor)
    lower = baseline - sensitivity * scale
    upper = baseline + sensitivity * scale
    return baseline, lower, upper, scale


def _is_anomalous(observed: float, lower: float, upper: float, direction: str) -> bool:
    if direction == "below":
        return observed < lower
    if direction == "above":
        return observed > upper
    return observed < lower or observed > upper


def _find_target(
    aligned: Sequence[tuple[float, float | None]], evaluated_at: float, step_seconds: float
) -> float | None:
    if not aligned:
        return None
    start = aligned[0][0]
    index = round((evaluated_at - start) / step_seconds)
    if index < 0 or index >= len(aligned):
        return None
    ts, value = aligned[index]
    if abs(ts - evaluated_at) > 1e-6:
        return None
    return value


def _result(
    spec: AnomalySpec,
    series: Series,
    ctx: EvaluationContext,
    model_version: str,
    data_status: DataStatus,
    anomalous: bool | None,
    reason: str,
    details: Mapping[str, object],
) -> EvaluationResult:
    return EvaluationResult(
        series.key,
        spec.monitor_id,
        spec.config_version,
        model_version,
        ctx.evaluated_at,
        data_status,
        anomalous,
        reason,
        dict(details),
    )


def evaluate_anomaly(
    spec: AnomalySpec,
    series: Series,
    ctx: EvaluationContext,
    *,
    excluded_intervals: Sequence[tuple[float, float]] = (),
) -> EvaluationResult:
    """Evaluate one anomaly monitor tick against one already-collected series.

    ``excluded_intervals`` is a seam for Task 6's lifecycle state machine: it
    should pass known-fault windows and the currently-active-anomaly interval
    (if any) here so that an ongoing episode never contaminates its own
    training baseline. Task 3 does not track that state itself — lifecycle
    tracking is Task 6's responsibility — but the training-set filter is
    wired to accept it today so Task 6 has nothing to retrofit.

    Training only ever uses points strictly before ``ctx.training_cutoff``,
    and never ``ctx.maintenance``/``excluded_intervals`` windows; the current
    evaluation point itself is never part of its own baseline.
    """

    if ctx.training_cutoff > ctx.evaluated_at:
        raise ValueError(
            f"{spec.monitor_id}: EvaluationContext.training_cutoff ({ctx.training_cutoff!r}) "
            f"must not be after evaluated_at ({ctx.evaluated_at!r})"
        )

    model_version = f"{spec.algorithm}-v1"
    step_seconds = float(spec.evaluation_interval_seconds)

    if not series.samples:
        return _result(
            spec, series, ctx, model_version, DataStatus.INSUFFICIENT_DATA, None,
            "no samples available for this series", {},
        )

    aligned = align_samples(series.samples, step_seconds)
    target_value = _find_target(aligned, ctx.evaluated_at, step_seconds)
    if target_value is None:
        return _result(
            spec, series, ctx, model_version, DataStatus.INSUFFICIENT_DATA, None,
            "no observed value at evaluated_at; cannot score this tick", {},
        )

    excluded_windows = tuple(ctx.maintenance) + tuple(excluded_intervals)

    def _usable(ts: float) -> bool:
        return ts < ctx.training_cutoff and not _in_any_window(ts, excluded_windows)

    training_points = [(ts, value) for ts, value in aligned if value is not None and _usable(ts)]

    if spec.algorithm == "seasonal_robust":
        result = _evaluate_seasonal_robust(spec, series, ctx, model_version, training_points, target_value)
    else:
        result = _evaluate_rolling_basic(spec, series, ctx, model_version, training_points, target_value)

    if result.data_status == DataStatus.READY and _in_any_window(ctx.evaluated_at, ctx.maintenance):
        details = dict(result.details)
        details["maintenance_suppressed"] = True
        return _result(
            spec, series, ctx, model_version, DataStatus.READY, False,
            "maintenance window active at evaluated_at; alarm suppressed", details,
        )
    return result


def _evaluate_seasonal_robust(
    spec: AnomalySpec,
    series: Series,
    ctx: EvaluationContext,
    model_version: str,
    training_points: Sequence[tuple[float, float]],
    target_value: float,
) -> EvaluationResult:
    assert spec.seasonality is not None  # enforced by config.py's algorithm contract check
    slot, _cycle = _slot_and_cycle(ctx.evaluated_at, spec.timezone, spec.seasonality, spec.slot_minutes)

    slot_values: list[float] = []
    slot_cycles: set[int] = set()
    for ts, value in training_points:
        point_slot, cycle = _slot_and_cycle(ts, spec.timezone, spec.seasonality, spec.slot_minutes)
        if point_slot != slot:
            continue
        slot_values.append(value)
        slot_cycles.add(cycle)

    if len(slot_cycles) < _MIN_SLOT_CYCLES:
        return _result(
            spec, series, ctx, model_version, DataStatus.WARMING_UP, None,
            f"insufficient historical cycles for slot {slot}: have {len(slot_cycles)}, "
            f"need {_MIN_SLOT_CYCLES} complete {spec.seasonality} cycles",
            {
                "slot": slot,
                "seasonality": spec.seasonality,
                "cycles_present": len(slot_cycles),
                "cycles_required": _MIN_SLOT_CYCLES,
                "slot_sample_count": len(slot_values),
            },
        )

    baseline, lower, upper, scale = _band(slot_values, spec.resolution_floor, spec.sensitivity)
    score = (target_value - baseline) / scale
    anomalous = _is_anomalous(target_value, lower, upper, spec.direction)

    details = {
        "baseline": baseline,
        "lower": lower,
        "upper": upper,
        "score": score,
        "range_label": "expected_behavior_range",
        "slot": slot,
        "seasonality": spec.seasonality,
        "cycles_present": len(slot_cycles),
        "slot_sample_count": len(slot_values),
        "observed": target_value,
    }
    reason = (
        f"value {target_value!r} outside expected behavior range [{lower!r}, {upper!r}] for slot {slot}"
        if anomalous
        else f"value {target_value!r} within expected behavior range [{lower!r}, {upper!r}] for slot {slot}"
    )
    return _result(spec, series, ctx, model_version, DataStatus.READY, anomalous, reason, details)


def _evaluate_rolling_basic(
    spec: AnomalySpec,
    series: Series,
    ctx: EvaluationContext,
    model_version: str,
    training_points: Sequence[tuple[float, float]],
    target_value: float,
) -> EvaluationResult:
    window = spec.rolling_window_evaluations or 0
    ordered = sorted(training_points, key=lambda pair: pair[0])
    recent = ordered[-window:] if window else []

    if len(recent) < window:
        return _result(
            spec, series, ctx, model_version, DataStatus.WARMING_UP, None,
            f"insufficient rolling history: have {len(recent)}, need {window} evaluations",
            {"rolling_points_present": len(recent), "rolling_window_evaluations": window},
        )

    values = [value for _ts, value in recent]
    baseline, lower, upper, scale = _band(values, spec.resolution_floor, spec.sensitivity)
    score = (target_value - baseline) / scale
    anomalous = _is_anomalous(target_value, lower, upper, spec.direction)

    details = {
        "baseline": baseline,
        "lower": lower,
        "upper": upper,
        "score": score,
        "range_label": "expected_behavior_range",
        "rolling_window_evaluations": window,
        "observed": target_value,
    }
    reason = (
        f"value {target_value!r} outside expected behavior range [{lower!r}, {upper!r}] (rolling_basic)"
        if anomalous
        else f"value {target_value!r} within expected behavior range [{lower!r}, {upper!r}] (rolling_basic)"
    )
    return _result(spec, series, ctx, model_version, DataStatus.READY, anomalous, reason, details)

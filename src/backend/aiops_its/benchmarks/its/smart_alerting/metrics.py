"""Pure scoring functions over ``ReplayResult``s (Task 12; no I/O).

Edge cases this module is careful about, per the plan's checklist:

- A case with zero ground-truth events must never silently report a
  misleadingly perfect (precision/recall = 1.0) or zero score: it reports
  ``None`` (excluded from the aggregate, not zero-filled) via
  :func:`event_match`/:func:`precision_recall`.
- A missed event is excluded from the MTTD average, never scored as
  ``MTTD=0`` -- that would look like instant detection. See
  :func:`mean_time_to_detect`.
- Forecast lead time / ETA error are computed only from predictions that
  actually ran (``data_status == READY``); a monitor stuck in
  ``WARMING_UP``/insufficient-confidence contributes no fabricated number.
"""

from __future__ import annotations

from collections.abc import Sequence
import statistics
from typing import Any

from aiops_its.benchmarks.its.smart_alerting.replay import ReplayResult

__all__ = [
    "Score",
    "event_match",
    "precision_recall",
    "false_positives_per_device_day",
    "mean_time_to_detect",
    "forecast_lead_time",
    "forecast_false_and_missed",
    "central_eta_error",
    "prediction_band_coverage",
    "overhead_summary",
    "summarize",
]

Score = dict[str, Any]  # {"value": float | None, "n": int, "note": str | None}


def _score(value: float | None, n: int, note: str | None = None) -> Score:
    return {"value": value, "n": n, "note": note}


# -- event matching -----------------------------------------------------------


def event_match(
    fault_windows: Sequence[tuple[float, float]], firing_events: Sequence[float], tolerance_seconds: float = 300.0
) -> dict[str, Any]:
    """Match each fault window to the earliest firing event inside [start - tol, end + tol].

    Returns matched (window -> detection timestamp or None if missed) and
    the firing events that matched no window at all (false positives).
    Never divides by the number of windows here; that is the callers'
    (precision_recall/mean_time_to_detect) job, each guarding their own
    zero-denominator case explicitly.
    """

    matched: dict[tuple[float, float], float | None] = {}
    used: set[float] = set()
    for window in fault_windows:
        start, end = window
        candidates = sorted(
            event for event in firing_events if (start - tolerance_seconds) <= event <= (end + tolerance_seconds) and event not in used
        )
        if candidates:
            matched[window] = candidates[0]
            used.add(candidates[0])
        else:
            matched[window] = None
    false_positive_events = tuple(event for event in firing_events if event not in used)
    return {"matched": matched, "false_positives": false_positive_events}


def precision_recall(
    fault_windows: Sequence[tuple[float, float]], firing_events: Sequence[float], tolerance_seconds: float = 300.0
) -> dict[str, Score]:
    """Precision/recall over event matching. Zero-event cases report ``None``, never a fabricated 1.0/0.0."""

    if not fault_windows and not firing_events:
        return {"precision": _score(None, 0, "no ground-truth events and no firing events"), "recall": _score(None, 0, "no ground-truth events")}
    match = event_match(fault_windows, firing_events, tolerance_seconds)
    hits = sum(1 for detected in match["matched"].values() if detected is not None)

    if fault_windows:
        recall = _score(hits / len(fault_windows), len(fault_windows))
    else:
        recall = _score(None, 0, "no ground-truth events to recall")

    if firing_events:
        precision = _score(hits / len(firing_events), len(firing_events))
    else:
        precision = _score(None, 0, "no firing events were raised")

    return {"precision": precision, "recall": recall}


def false_positives_per_device_day(
    fault_windows: Sequence[tuple[float, float]],
    firing_events: Sequence[float],
    series_duration_seconds: float,
    tolerance_seconds: float = 300.0,
) -> Score:
    if series_duration_seconds <= 0:
        return _score(None, 0, "non-positive series duration")
    match = event_match(fault_windows, firing_events, tolerance_seconds)
    device_days = series_duration_seconds / 86400.0
    return _score(len(match["false_positives"]) / device_days, len(firing_events))


def mean_time_to_detect(
    fault_windows: Sequence[tuple[float, float]], firing_events: Sequence[float], tolerance_seconds: float = 300.0
) -> Score:
    """Mean seconds from fault-window start to its matched detection.

    A missed fault (no matching firing event) is excluded from the mean --
    never zero-filled (that would misreport a missed detection as an
    instant one). If every fault was missed, or there are no faults at
    all, this returns ``None`` with a note, not ``0.0``.
    """

    if not fault_windows:
        return _score(None, 0, "no ground-truth events")
    match = event_match(fault_windows, firing_events, tolerance_seconds)
    delays = [detected - window[0] for window, detected in match["matched"].items() if detected is not None]
    missed = sum(1 for detected in match["matched"].values() if detected is None)
    if not delays:
        return _score(None, 0, f"every fault window was missed (0/{len(fault_windows)} detected)")
    note = f"{missed} of {len(fault_windows)} fault windows missed (excluded from this mean)" if missed else None
    return _score(statistics.fmean(delays), len(delays), note)


# -- forecast-specific scoring --------------------------------------------------


def forecast_lead_time(predictions: Sequence[dict[str, Any]], actual_crossing_at: float | None) -> Score:
    """Actual lead time: seconds between the first predictive-alarm tick and the real crossing.

    ``predictions`` entries must carry an ``anomalous`` flag (True only on
    ticks where the detector actually raised a predictive-crossing
    candidate, e.g. ``evaluate_forecast``'s ``alarm_candidate``/
    ``result.anomalous``). Requires ``actual_crossing_at`` (the
    ground-truth timestamp the series actually crossed the limit); without
    it this reports ``None`` rather than guessing one.
    """

    if actual_crossing_at is None:
        return _score(None, 0, "no ground-truth crossing timestamp supplied")
    first_alarm_tick = next((p["t"] for p in predictions if p.get("anomalous")), None)
    if first_alarm_tick is None:
        return _score(None, 0, "detector never raised a predictive crossing candidate")
    return _score(actual_crossing_at - first_alarm_tick, 1)


def forecast_false_and_missed(
    predictions: Sequence[dict[str, Any]], fault_windows: Sequence[tuple[float, float]], tolerance_seconds: float = 300.0
) -> dict[str, Score]:
    """Count forecast predictions that fired with no matching real event (false) and real events never predicted (missed)."""

    predicted_firings = [p["t"] for p in predictions if p.get("anomalous")]
    match = event_match(fault_windows, predicted_firings, tolerance_seconds)
    missed = sum(1 for detected in match["matched"].values() if detected is None)
    return {
        "false_predictions": _score(float(len(match["false_positives"])), len(predicted_firings)),
        "missed_events": _score(float(missed), len(fault_windows)) if fault_windows else _score(None, 0, "no ground-truth events"),
    }


def central_eta_error(predictions: Sequence[dict[str, Any]], actual_crossing_at: float | None) -> Score:
    """Mean absolute error between each tick's central-ETA-implied crossing time and the real crossing time."""

    if actual_crossing_at is None:
        return _score(None, 0, "no ground-truth crossing timestamp supplied")
    errors = []
    for p in predictions:
        eta = p.get("central_eta_seconds")
        t = p.get("t")
        if eta is None or t is None:
            continue
        predicted_crossing = t + eta
        errors.append(abs(predicted_crossing - actual_crossing_at))
    if not errors:
        return _score(None, 0, "no ticks produced a central ETA (quality gate never passed)")
    return _score(statistics.fmean(errors), len(errors))


def prediction_band_coverage(predictions: Sequence[dict[str, Any]], lowers: Sequence[float], uppers: Sequence[float]) -> Score:
    """Empirical fraction of observed values inside their tick's [lower, upper] prediction band."""

    if not predictions or len(lowers) != len(predictions) or len(uppers) != len(predictions):
        return _score(None, 0, "no aligned prediction-band samples")
    covered = sum(1 for p, lower, upper in zip(predictions, lowers, uppers) if p.get("observed") is not None and lower <= p["observed"] <= upper)
    return _score(covered / len(predictions), len(predictions))


# -- overhead -------------------------------------------------------------------


def overhead_summary(results: Sequence[ReplayResult]) -> dict[str, Any]:
    """Resource/query overhead proxy: ticks evaluated and data-status mix, per detector.

    This replay harness issues no real Prometheus queries, so "query
    overhead" here is reported as tick/series counts (a deterministic,
    reproducible proxy), not wall-clock timing -- wall-clock numbers from an
    unthrottled synthetic loop would not transfer to a real deployment and
    would be misleading to report as if they did.
    """

    by_detector: dict[str, dict[str, Any]] = {}
    for result in results:
        bucket = by_detector.setdefault(result.detector, {"ticks": 0, "cases": 0, "data_status_counts": {}})
        bucket["ticks"] += result.ticks_evaluated
        bucket["cases"] += 1
        for status, count in result.data_status_counts.items():
            bucket["data_status_counts"][status] = bucket["data_status_counts"].get(status, 0) + count
    return by_detector


# -- top-level summary -----------------------------------------------------------


def summarize(results: Sequence[ReplayResult], tolerance_seconds: float = 300.0) -> dict[str, Any]:
    """Aggregate every ``ReplayResult`` into a report-ready dict, grouped by detector then case."""

    by_detector: dict[str, dict[str, Any]] = {}
    for result in results:
        pr = precision_recall(result.fault_windows, result.firing_events, tolerance_seconds)
        mttd = mean_time_to_detect(result.fault_windows, result.firing_events, tolerance_seconds)
        fp_per_day = false_positives_per_device_day(
            result.fault_windows, result.firing_events, result.duration_seconds, tolerance_seconds
        )
        case_entry = {
            "case_id": result.case_id,
            "kind": result.kind,
            "seed": result.seed,
            "ticks_evaluated": result.ticks_evaluated,
            "firing_events": result.firing_events,
            "cleared_events": result.cleared_events,
            "fault_windows": result.fault_windows,
            "precision": pr["precision"],
            "recall": pr["recall"],
            "mttd_seconds": mttd,
            "false_positives_per_device_day": fp_per_day,
            "data_status_counts": result.data_status_counts,
            "synthetic": result.synthetic,
            "provenance": result.provenance,
        }
        by_detector.setdefault(result.detector, {})[f"{result.case_id}:seed{result.seed}"] = case_entry
    return {"by_detector": by_detector, "overhead": overhead_summary(results)}

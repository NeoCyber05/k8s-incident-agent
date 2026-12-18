"""Robust linear forecast with horizon-specific uncertainty (Task 4).

Pure statistical algorithm only -- no Prometheus I/O, no database, and no
alarm-lifecycle/persistence-streak state. ``evaluate_forecast`` is called
once per evaluation tick by Task 6's lifecycle state machine, which owns
persistence-streak counting and phase transitions; this module only ever
reports "is a limit crossing predicted inside the horizon right now",
never "has it been predicted for N consecutive ticks".

v1 implements exactly one algorithm (design doc section 6): ``robust_linear``
-- a Huber-robust linear regression fit on a finite, recent window, with a
rolling-origin hindcast (fit-and-predict replayed on *past* windows whose
true outcome is already known) used to judge whether the fit is trustworthy
enough to alarm on. There is no SARIMA and no seasonal forecasting in v1;
"ETA" is always a straight-line trend-conditional estimate.

ETA framing (design doc section 6, quoted in Vietnamese in the design doc):
"ETA la uoc luong dieu kien giu xu huong, khong la thoi diem chay/hong chac
chan" -- the ETA is an estimate *conditional on the current trend holding*,
never a guaranteed failure time. This module reports two distinct ETAs:

- ``central_eta_seconds``: when the fitted line itself would cross the
  limit, assuming the trend holds exactly.
- ``bound_eta_seconds``: when the *dangerous-side* uncertainty bound (the
  hindcast-calibrated worst case, not the central line) would cross the
  limit. This is the one that actually drives the predictive alarm
  candidate, because it is the earlier (more conservative) of the two
  whenever the series is trending the wrong way.

If the rolling-origin hindcast can't meet policy (too few historical
origins, too much historical error, or a recent unmodelled discontinuity),
this module returns an explicit "insufficient confidence" result rather
than inventing an arbitrary uncertainty margin -- this is *not* the same
thing as a normal/not-anomalous verdict, and it does not touch the
independent actual-threshold safety rules that keep running regardless of
this module's output.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Mapping, Sequence

import numpy as np
from sklearn.linear_model import HuberRegressor

from k8s_incident_agent.detection.smart.config import ForecastSpec
from k8s_incident_agent.detection.smart.models import DataStatus, EvaluationContext, EvaluationResult, Series
from k8s_incident_agent.detection.smart.series import align_samples, coverage_ratio

__all__ = ["ForecastFit", "fit_forecast", "crossing_eta", "evaluate_forecast"]

# --- Policy defaults --------------------------------------------------------
#
# These are v1 pilot defaults (design doc section 6: window/horizon values
# are explicitly "mac dinh thu nghiem, phai calibration tren dung sampling
# rate va thiet bi" -- experimental defaults that must be calibrated per
# real sampling rate/device). They are derived from the monitor's own
# ``resolution_floor`` (the smallest physically meaningful change Task 1's
# config layer already validated for this sensor) rather than an invented
# flat number or confidence percentage, per the plan's explicit instruction
# to set policy defaults "from sensor resolution/validation fixture, not
# arbitrary confidence percentages".

#: A hindcast q90 absolute error larger than this many ``resolution_floor``
#: units means the linear fit is not usefully predictive at this horizon.
MAX_HINDCAST_ERROR_FLOOR_MULTIPLE = 8.0

#: Rolling-origin hindcast needs at least this many origins -- historical
#: (fit-before-origin, actual-outcome-at-origin+horizon) pairs, each
#: time-disjoint from the current evaluation window -- before its residual
#: quantiles are trusted (plan Task 4 checklist; design doc section 6).
MIN_HINDCAST_ORIGINS = 20

#: A step-to-step jump inside the *live* fit window that is more than this
#: many robust (MAD-based) "typical step sizes" away from the window's own
#: recent step history is treated as an unmodelled discontinuity (e.g. a
#: disk-cleanup freeing space, which must never be read as "the trend
#: reversed smoothly"). This is a simple, explicitly documented heuristic
#: -- not a general change-point model -- and is a policy default subject
#: to tuning once real device history is available (design doc section 10).
DISCONTINUITY_STEP_MULTIPLE = 10.0

_MIN_FIT_POINTS = 3
_SECONDS_PER_MINUTE = 60.0
_ZERO_SLOPE_EPSILON = 1e-12


@dataclass(frozen=True, slots=True)
class ForecastFit:
    """Outcome of fitting and hindcast-validating one robust_linear forecast.

    The fitted line is ``value(t) = intercept_at_reference +
    slope_per_second * (t - reference_time)``. ``prediction_at_horizon``/
    ``prediction_lower``/``prediction_upper`` are the central forecast and
    its hindcast-calibrated 90% prediction interval at exactly
    ``horizon_seconds`` after ``reference_time``.

    ``quality_ok`` is False whenever the rolling-origin hindcast could not
    be computed to policy (too few origins, error too large, invalid/
    non-finite floor, or an unmodelled discontinuity in the live window).
    Callers must never treat ``prediction_lower``/``prediction_upper`` (or
    any ETA derived from them) as meaningful when ``quality_ok`` is False --
    they may be NaN placeholders in that case.
    """

    slope_per_second: float
    intercept_at_reference: float
    reference_time: float
    horizon_seconds: int
    prediction_at_horizon: float
    prediction_lower: float
    prediction_upper: float
    hindcast_origin_count: int
    hindcast_error_q90: float | None
    quality_ok: bool
    quality_reason: str


def _fit_line(points: Sequence[tuple[float, float]]) -> tuple[float, float, float] | None:
    """Fit a Huber-robust line on centered, minutes-scaled timestamps.

    Centering on the window midpoint and scaling to minutes keeps the
    regressor numerically well-conditioned regardless of how large the raw
    epoch-second timestamps are. Returns
    ``(slope_per_second, intercept_at_midpoint, midpoint_timestamp)``, or
    ``None`` if there are too few points or every point shares one
    timestamp (a degenerate, unfittable window).
    """

    if len(points) < _MIN_FIT_POINTS:
        return None
    timestamps = np.asarray([ts for ts, _ in points], dtype=float)
    values = np.asarray([value for _, value in points], dtype=float)
    low, high = float(timestamps.min()), float(timestamps.max())
    if high == low:
        return None
    midpoint = (low + high) / 2.0
    x_minutes = ((timestamps - midpoint) / _SECONDS_PER_MINUTE).reshape(-1, 1)
    model = HuberRegressor()
    try:
        model.fit(x_minutes, values)
    except (ValueError, ArithmeticError):
        return None
    slope_per_minute = float(model.coef_[0])
    slope_per_second = slope_per_minute / _SECONDS_PER_MINUTE
    intercept = float(model.intercept_)
    if not math.isfinite(slope_per_second) or not math.isfinite(intercept):
        return None
    return slope_per_second, intercept, midpoint


def _predict(slope_per_second: float, intercept: float, reference: float, at: float) -> float:
    return intercept + slope_per_second * (at - reference)


def _has_discontinuity(points: Sequence[tuple[float, float]]) -> bool:
    """Flag a recent unmodelled level shift inside a fit window.

    Heuristic: look at the *last* step-to-step delta in ``points`` (the
    most recent change) and compare it, in a robust MAD-based sense, to the
    spread of all earlier deltas in the same window. A disk-cleanup-style
    sudden drop (or any other sudden reset) produces one delta far outside
    the typical step size, which this flags; a smoothly accelerating or
    decelerating ramp does not, because consecutive deltas change gradually
    relative to each other.

    This is intentionally a simple, single-most-recent-step check, not a
    general change-point detector -- design doc section 10 lists "disk
    reset/cleanup/counter error" as a required test case to defend against,
    not a problem this module claims to solve in general.
    """

    if len(points) < 4:
        return False
    ordered = sorted(points, key=lambda pair: pair[0])
    values = [value for _, value in ordered]
    deltas = np.asarray([values[i + 1] - values[i] for i in range(len(values) - 1)], dtype=float)
    if len(deltas) < 3:
        return False
    last = deltas[-1]
    history = deltas[:-1]
    history_median = float(np.median(history))
    spread = float(np.median(np.abs(history - history_median)))
    if spread <= 0:
        # No variability in prior steps at all (a perfectly flat run); fall
        # back to the largest prior magnitude instead of a zero floor, so a
        # single big jump after total flatness is still flagged.
        spread = float(np.max(np.abs(history))) if len(history) else 0.0
    if spread <= 0:
        return False
    return bool(abs(last - history_median) > DISCONTINUITY_STEP_MULTIPLE * spread)


def crossing_eta(
    observed: float,
    slope_per_second: float,
    limit: float,
    direction: str,
) -> float | None:
    """Seconds until a straight-line trend from ``observed`` reaches ``limit``.

    Returns ``0.0`` if ``observed`` has already crossed ``limit`` in
    ``direction``. Returns ``None`` if the slope is zero/wrong-direction
    (never trending toward the limit) or ``direction`` has no single
    crossing target (``"both"``) -- never a negative or fabricated ETA.
    """

    if direction == "above":
        if observed >= limit:
            return 0.0
        if slope_per_second <= _ZERO_SLOPE_EPSILON:
            return None
        return (limit - observed) / slope_per_second
    if direction == "below":
        if observed <= limit:
            return 0.0
        if slope_per_second >= -_ZERO_SLOPE_EPSILON:
            return None
        return (limit - observed) / slope_per_second
    # direction == "both": a forecast monitor has no single crossing target
    # to report an ETA against; this is not an error, just "not applicable".
    return None


def fit_forecast(
    points: Sequence[tuple[float, float]],
    horizon_seconds: int,
    floor: float,
    *,
    fit_window_seconds: int,
    step_seconds: float,
    min_hindcast_coverage: float = 0.0,
) -> ForecastFit:
    """Fit a robust_linear forecast and judge it via rolling-origin hindcast.

    ``points`` is ascending ``(timestamp, value)`` pairs and must cover
    *at least* the live fit window (its most recent ``fit_window_seconds``)
    plus enough prehistory to generate ``MIN_HINDCAST_ORIGINS``
    time-disjoint ``horizon_seconds``-ahead historical origins. The fit
    window alone is never enough for this on its own -- e.g. a 120-minute
    thermal fit window cannot by itself supply 20 disjoint 30-minute-horizon
    origins; callers must acquire history beyond the fit window.

    ``floor`` is the maximum acceptable q90 hindcast absolute error -- a
    quality/error floor derived from sensor resolution (see
    ``MAX_HINDCAST_ERROR_FLOOR_MULTIPLE``), not the raw ``resolution_floor``
    itself and not an arbitrary number. ``step_seconds`` is the series'
    sampling cadence, used only to judge each candidate origin's own
    fit-window coverage against ``min_hindcast_coverage``.

    Returns a ``ForecastFit`` whose ``quality_ok`` is False (with a specific
    ``quality_reason``) whenever hindcast requirements for policy
    confidence aren't met: this function never attaches a fabricated
    prediction interval in that case.
    """

    ordered = sorted(points, key=lambda pair: pair[0])
    value_by_ts: dict[float, float] = {ts: value for ts, value in ordered}

    if not ordered:
        return ForecastFit(0.0, 0.0, 0.0, horizon_seconds, math.nan, math.nan, math.nan, 0, None, False, "no_data")

    live_window_end = ordered[-1][0]
    live_window_start = live_window_end - fit_window_seconds
    live_points = [(ts, value) for ts, value in ordered if live_window_start <= ts <= live_window_end]

    live_fit = _fit_line(live_points)
    if live_fit is None:
        return ForecastFit(
            0.0, 0.0, live_window_end, horizon_seconds, math.nan, math.nan, math.nan,
            0, None, False, "degenerate_live_fit",
        )
    slope_per_second, intercept, reference_time = live_fit
    prediction_at_horizon = _predict(slope_per_second, intercept, reference_time, live_window_end + horizon_seconds)

    discontinuity = _has_discontinuity(live_points)

    # Rolling-origin hindcast: each origin is a *past* point whose own
    # fit-before-origin window, plus its horizon-ahead outcome, are both
    # fully before the live window's own data -- i.e. strictly disjoint
    # from the current evaluation window, never overlapping it.
    current_fit_start = live_window_start
    expected_window_count = max(1, round(fit_window_seconds / step_seconds)) if step_seconds > 0 else 1

    errors: list[float] = []
    for origin_ts, _origin_value in ordered:
        if origin_ts + horizon_seconds > current_fit_start:
            continue
        target_ts = origin_ts + horizon_seconds
        actual = value_by_ts.get(target_ts)
        if actual is None:
            continue
        window_pts = [(ts, value) for ts, value in ordered if origin_ts - fit_window_seconds <= ts < origin_ts]
        if len(window_pts) < _MIN_FIT_POINTS:
            continue
        if min_hindcast_coverage > 0 and len(window_pts) / expected_window_count < min_hindcast_coverage:
            continue
        origin_fit = _fit_line(window_pts)
        if origin_fit is None:
            continue
        o_slope, o_intercept, o_reference = origin_fit
        predicted = _predict(o_slope, o_intercept, o_reference, target_ts)
        errors.append(actual - predicted)

    origin_count = len(errors)

    if origin_count < MIN_HINDCAST_ORIGINS:
        return ForecastFit(
            slope_per_second, intercept, reference_time, horizon_seconds,
            prediction_at_horizon, math.nan, math.nan, origin_count, None, False, "insufficient_hindcast",
        )

    abs_errors = np.abs(np.asarray(errors, dtype=float))
    error_q90 = float(np.quantile(abs_errors, 0.9))

    if not math.isfinite(floor) or floor <= 0:
        return ForecastFit(
            slope_per_second, intercept, reference_time, horizon_seconds,
            prediction_at_horizon, math.nan, math.nan, origin_count, error_q90, False, "invalid_quality_floor",
        )

    if discontinuity:
        return ForecastFit(
            slope_per_second, intercept, reference_time, horizon_seconds,
            prediction_at_horizon, math.nan, math.nan, origin_count, error_q90, False, "unmodelled_discontinuity",
        )

    if error_q90 > floor:
        return ForecastFit(
            slope_per_second, intercept, reference_time, horizon_seconds,
            prediction_at_horizon, math.nan, math.nan, origin_count, error_q90, False, "hindcast_error_exceeds_floor",
        )

    q_low, q_high = np.quantile(np.asarray(errors, dtype=float), [0.05, 0.95])
    prediction_lower = prediction_at_horizon + float(q_low)
    prediction_upper = prediction_at_horizon + float(q_high)

    return ForecastFit(
        slope_per_second, intercept, reference_time, horizon_seconds,
        prediction_at_horizon, prediction_lower, prediction_upper,
        origin_count, error_q90, True, "ok",
    )


def _value_at(aligned: Sequence[tuple[float, float | None]], timestamp: float, step_seconds: float) -> float | None:
    if not aligned:
        return None
    start = aligned[0][0]
    index = round((timestamp - start) / step_seconds)
    if index < 0 or index >= len(aligned):
        return None
    ts, value = aligned[index]
    if abs(ts - timestamp) > 1e-6:
        return None
    return value


def _in_any_window(timestamp: float, windows: Sequence[tuple[float, float]]) -> bool:
    return any(start <= timestamp < end for start, end in windows)


def _result(
    spec: ForecastSpec,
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


def evaluate_forecast(spec: ForecastSpec, series: Series, ctx: EvaluationContext) -> EvaluationResult:
    """Evaluate one forecast monitor tick against one already-collected series.

    Training/hindcast only ever use points strictly within ``series`` that
    fall outside ``ctx.maintenance`` windows and at/before ``ctx.evaluated_at``
    -- the live fit intentionally includes the current reading itself
    (unlike the anomaly algorithms' leave-current-point-out baseline),
    because forecasting is explicitly about projecting the current trend
    forward, not scoring the current point against a historical baseline.

    Returns a result whose ``anomalous`` is only ever True when the
    dangerous-side uncertainty bound is projected to cross
    ``spec.limit`` within ``spec.horizon_seconds`` *and* the rolling-origin
    hindcast passes quality policy. When quality policy fails, this
    reports an explicit "insufficient confidence" result (``anomalous`` is
    ``None``, ``data_status`` is not ``READY``) -- this is deliberately not
    the same thing as "normal"; it does not say anything about (and must
    never be confused with) the independent actual-threshold safety rules,
    which this module does not touch.
    """

    if ctx.training_cutoff > ctx.evaluated_at:
        raise ValueError(
            f"{spec.monitor_id}: EvaluationContext.training_cutoff ({ctx.training_cutoff!r}) "
            f"must not be after evaluated_at ({ctx.evaluated_at!r})"
        )

    model_version = f"{spec.algorithm}-v1"

    # Defensive counter rejection: Task 2's prepare_series() is responsible
    # for converting a raw cumulative counter into a rate series before it
    # ever reaches a forecast monitor. A forecast monitor's own config must
    # already declare value_type="gauge" (the only type this algorithm
    # knows how to extrapolate); refuse outright rather than silently
    # extrapolate an unconverted counter.
    if spec.value_type != "gauge":
        return _result(
            spec, series, ctx, model_version, DataStatus.ERROR, None,
            f"forecast requires a gauge/rate series, got value_type={spec.value_type!r}; "
            "counters must be rate-converted (Task 2's prepare_series) before reaching forecast",
            {},
        )

    if spec.limit is None:
        return _result(
            spec, series, ctx, model_version, DataStatus.ERROR, None,
            "forecast monitor has no configured limit; cannot evaluate a crossing", {},
        )

    if not series.samples:
        return _result(
            spec, series, ctx, model_version, DataStatus.INSUFFICIENT_DATA, None,
            "no samples available for this series", {},
        )

    step_seconds = float(spec.evaluation_interval_seconds)
    aligned = align_samples(series.samples, step_seconds)

    target_value = _value_at(aligned, ctx.evaluated_at, step_seconds)
    if target_value is None:
        return _result(
            spec, series, ctx, model_version, DataStatus.INSUFFICIENT_DATA, None,
            "no observed value at evaluated_at; cannot anchor a forecast", {},
        )

    live_window_end = ctx.evaluated_at
    live_window_start = live_window_end - spec.fit_window_seconds

    live_window_aligned = [(ts, value) for ts, value in aligned if live_window_start <= ts <= live_window_end]
    live_coverage = coverage_ratio(live_window_aligned)
    if live_coverage < spec.min_coverage_ratio:
        return _result(
            spec, series, ctx, model_version, DataStatus.WARMING_UP, None,
            f"live fit-window coverage {live_coverage:.2f} below required {spec.min_coverage_ratio:.2f}",
            {"live_coverage": live_coverage, "min_coverage_ratio": spec.min_coverage_ratio},
        )

    usable_points = [
        (ts, value)
        for ts, value in aligned
        if value is not None and ts <= ctx.evaluated_at and not _in_any_window(ts, ctx.maintenance)
    ]

    quality_floor = spec.resolution_floor * MAX_HINDCAST_ERROR_FLOOR_MULTIPLE

    fit = fit_forecast(
        usable_points,
        spec.horizon_seconds,
        quality_floor,
        fit_window_seconds=spec.fit_window_seconds,
        step_seconds=step_seconds,
        min_hindcast_coverage=spec.hindcast_min_coverage_ratio,
    )

    base_details = {
        "slope": fit.slope_per_second,
        "limit": spec.limit,
        "hindcast_origin_count": fit.hindcast_origin_count,
        "hindcast_error_q90": fit.hindcast_error_q90,
        "hindcast_coverage": min(1.0, fit.hindcast_origin_count / MIN_HINDCAST_ORIGINS),
        "quality_reason": fit.quality_reason,
        "fit_window_seconds": spec.fit_window_seconds,
        "horizon_seconds": spec.horizon_seconds,
        "observed": target_value,
    }

    if not fit.quality_ok:
        return _result(
            spec, series, ctx, model_version, DataStatus.WARMING_UP, None,
            f"insufficient confidence for predictive forecast: {fit.quality_reason} "
            "(actual-threshold safety rules are independent and keep running)",
            base_details,
        )

    central_eta = crossing_eta(target_value, fit.slope_per_second, spec.limit, spec.direction)

    # The dangerous-side uncertainty bound is modelled as a line through the
    # same reference point, whose "effective slope" blends the central
    # fit's slope with the extra drift implied by the hindcast's
    # dangerous-side residual quantile growing linearly from 0 (now) to
    # that quantile's offset at horizon_seconds. This keeps central vs.
    # bound ETA both expressible through crossing_eta while treating the
    # uncertainty band's width as a (documented, policy-level) linear
    # function of lead time rather than inventing a second, unrelated model.
    if spec.direction == "above":
        dangerous_offset = fit.prediction_upper - fit.prediction_at_horizon
    elif spec.direction == "below":
        dangerous_offset = fit.prediction_lower - fit.prediction_at_horizon
    else:
        dangerous_offset = 0.0
    bound_slope = fit.slope_per_second + dangerous_offset / spec.horizon_seconds
    bound_eta = crossing_eta(target_value, bound_slope, spec.limit, spec.direction)

    alarm_candidate = bound_eta is not None and bound_eta <= spec.horizon_seconds

    details = dict(base_details)
    details.update(
        {
            "prediction_lower": fit.prediction_lower,
            "prediction_upper": fit.prediction_upper,
            "prediction_at_horizon": fit.prediction_at_horizon,
            "central_eta_seconds": central_eta,
            "bound_eta_seconds": bound_eta,
            # eta_seconds is the alarm-relevant ETA (the dangerous bound),
            # kept distinct from central_eta_seconds per the design doc's
            # requirement that evidence separate the two.
            "eta_seconds": bound_eta,
        }
    )

    if alarm_candidate:
        reason = (
            f"forecast: dangerous-side uncertainty bound projected to cross limit {spec.limit!r} "
            f"within horizon ({bound_eta:.0f}s <= {spec.horizon_seconds}s); central trend ETA "
            f"{('%.0fs' % central_eta) if central_eta is not None else 'n/a'}"
        )
    else:
        reason = (
            f"forecast: no predicted crossing of limit {spec.limit!r} within horizon "
            f"{spec.horizon_seconds}s (bound ETA "
            f"{('%.0fs' % bound_eta) if bound_eta is not None else 'n/a'})"
        )

    return _result(spec, series, ctx, model_version, DataStatus.READY, alarm_candidate, reason, details)

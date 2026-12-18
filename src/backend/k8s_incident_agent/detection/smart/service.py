"""Detector dispatch (Task 6): routes a validated monitor spec to its pure
algorithm module.

Pure glue only -- no I/O, no persistence/lifecycle-streak state (that is
``lifecycle.py``'s job; see that module for the alarm state machine built on
top of the ``EvaluationResult`` values this module produces).
``SmartDetectionService.evaluate`` is the single place that knows how each
monitor ``kind`` maps onto the shape its Task 3-5 algorithm module expects:

- ``anomaly``/``forecast``: :func:`k8s_incident_agent.detection.smart.seasonal.
  evaluate_anomaly` / :func:`k8s_incident_agent.detection.smart.forecast.
  evaluate_forecast` each take and return exactly *one* series/result, so
  this module fans a monitor's input series tuple out into one call per
  series.
- ``outlier``: :func:`k8s_incident_agent.detection.smart.outlier.evaluate_outliers`
  already takes every peer series together and returns one result per peer
  (same order), so this module passes the whole tuple through unchanged.

In every case, the returned tuple is 1:1 with the input ``series`` tuple, in
the same order, so a caller (Task 7) can zip them back together to recover
each result's originating ``Series`` -- and, from it, ``observed_at`` for
``derive_observation_id`` below.
"""

from __future__ import annotations

from k8s_incident_agent.detection.smart.config import AnomalySpec, ForecastSpec, OutlierSpec
from k8s_incident_agent.detection.smart.forecast import evaluate_forecast
from k8s_incident_agent.detection.smart.models import EvaluationContext, EvaluationResult, Series
from k8s_incident_agent.detection.smart.outlier import evaluate_outliers
from k8s_incident_agent.detection.smart.seasonal import evaluate_anomaly

__all__ = ["SmartDetectionService", "derive_observation_id"]


def derive_observation_id(series: Series) -> str:
    """A sortable identity for "this underlying measurement", not the tick.

    Built from ``series.observed_at`` (the timestamp of the freshest actual
    sample Task 2's reader found, per ``series.py``/``prepare_series``) --
    never from ``EvaluationContext.evaluated_at`` (the worker's wall-clock
    tick), so that re-querying the same stale data at two different ticks
    yields the *same* observation id and therefore never fools
    ``lifecycle.advance_alarm``'s streak counters.

    The zero-padded fixed-width encoding makes plain string ``<``/``==``
    comparison agree with numeric timestamp order, which is exactly what
    ``advance_alarm`` relies on to detect exact repeats and out-of-order
    delivery.
    """

    if series.observed_at is None:
        return "none"
    return f"obs:{series.observed_at:020.6f}"


class SmartDetectionService:
    """Routes one validated monitor spec + its input series to its algorithm."""

    def evaluate(
        self,
        spec: AnomalySpec | ForecastSpec | OutlierSpec,
        series: tuple[Series, ...],
        ctx: EvaluationContext,
    ) -> tuple[EvaluationResult, ...]:
        """Evaluate ``spec`` for one tick against every series in ``series``.

        Returns one ``EvaluationResult`` per entry in ``series``, in the
        same order. Pure dispatch: holds no state across calls and performs
        no I/O itself (acquisition already happened in Task 2; lifecycle
        streak-tracking happens afterward in Task 6's ``lifecycle`` module).
        """

        if isinstance(spec, AnomalySpec):
            return tuple(evaluate_anomaly(spec, one, ctx) for one in series)
        if isinstance(spec, ForecastSpec):
            return tuple(evaluate_forecast(spec, one, ctx) for one in series)
        if isinstance(spec, OutlierSpec):
            return evaluate_outliers(spec, series, ctx)
        raise TypeError(f"SmartDetectionService.evaluate: unknown monitor spec type {type(spec)!r}")  # pragma: no cover

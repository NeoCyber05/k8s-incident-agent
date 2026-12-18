"""Evaluate gateway SLOs from each application's canonical Prometheus signals.

Availability is one minus the mean error ratio while gateway traffic is observed.
Latency attainment is
the share of observed minutes whose P95 meets the threshold, not the share of
individual requests. Missing or invalid observations never count as zero.
"""

from __future__ import annotations

import asyncio
import math
from collections.abc import Iterable
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict

from k8s_incident_agent.lab.application_catalog import LabApplication
from k8s_incident_agent.telemetry.prometheus import PrometheusQueryError

SloState = Literal["met", "at_risk", "breached", "no_data"]
SHORT_WINDOW = "5m"
LONG_WINDOW = "1h"
FAST_BURN = 2.0
LOW_BUDGET = 0.25
HISTORY_SECONDS = 3600
SERIES_STEP_SECONDS = 300
SERIES_POINTS = HISTORY_SECONDS // SERIES_STEP_SECONDS + 1
_SEVERITY: dict[SloState, int] = {"no_data": 0, "met": 1, "at_risk": 2, "breached": 3}


class PrometheusQuerier(Protocol):
    async def query(self, expression: str) -> list[dict[str, Any]]: ...

    async def query_range(
        self, expression: str, start: float, end: float, step: str = "15s"
    ) -> list[dict[str, Any]]: ...


class SloObjective(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    kind: Literal["availability", "latency"]
    objective: float
    threshold_ms: int | None = None
    attained: float | None
    budget_remaining: float | None
    burn_rate_short: float | None
    burn_rate_long: float | None
    series: list[float | None]
    state: SloState


class ApplicationSlo(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    application_id: str
    display_name: str
    namespace: str
    service_name: str | None = None
    compliance_window: str
    state: SloState
    reason: str | None = None
    objectives: list[SloObjective]


def _finite(raw: Any) -> float | None:
    if isinstance(raw, bool):
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError, OverflowError):
        return None
    return value if math.isfinite(value) else None


def _ratio(raw: Any) -> float | None:
    value = _finite(raw)
    return value if value is not None and 0 <= value <= 1 else None


def _single_series(result: Any) -> dict[str, Any] | None:
    # The recording rules are per-service. Even a scoped gateway query can have
    # duplicate series from multiple clusters; choosing the first hides ambiguity.
    if not isinstance(result, list) or len(result) != 1 or not isinstance(result[0], dict):
        return None
    return result[0]


def _scalar(result: Any) -> float | None:
    row = _single_series(result)
    value = row.get("value") if row else None
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        return None
    return _ratio(value[1])


def _series(result: Any, start: float, *, ratio: bool) -> list[float | None]:
    row = _single_series(result)
    points = row.get("values") if row else None
    if not isinstance(points, list) or not points:
        return []
    slots: list[float | None] = [None] * SERIES_POINTS
    seen: set[int] = set()
    for point in points:
        if not isinstance(point, (list, tuple)) or len(point) != 2:
            continue
        timestamp = _finite(point[0])
        if timestamp is None:
            continue
        position = (timestamp - start) / SERIES_STEP_SECONDS
        index = round(position)
        if not 0 <= index < SERIES_POINTS or not math.isclose(position, index, abs_tol=1e-6):
            continue
        value = _ratio(point[1]) if ratio else _finite(point[1])
        if value is not None and value < 0:
            value = None
        slots[index] = None if index in seen else value
        seen.add(index)
    return slots


def _complement(value: float | None) -> float | None:
    return None if value is None else 1 - value


def _burn(good: float | None, objective: float) -> float | None:
    return None if good is None else (1 - good) / (1 - objective)


def classify(
    attained: float | None,
    objective: float,
    budget_remaining: float | None,
    burn_rate_short: float | None,
) -> SloState:
    if attained is None:
        return "no_data"
    if attained < objective:
        return "breached"
    if (budget_remaining is not None and budget_remaining < LOW_BUDGET) or (
        burn_rate_short is not None and burn_rate_short >= FAST_BURN
    ):
        return "at_risk"
    return "met"


def overall_state(states: Iterable[SloState]) -> SloState:
    return max(states, key=_SEVERITY.__getitem__, default="no_data")


def _objective(
    kind: Literal["availability", "latency"],
    objective: float,
    good_window: float | None,
    good_short: float | None,
    good_long: float | None,
    series: list[float | None],
    threshold_ms: int | None = None,
) -> SloObjective:
    spent = _burn(good_window, objective)
    budget = None if spent is None else 1 - spent
    burn_short = _burn(good_short, objective)
    return SloObjective(
        kind=kind,
        objective=objective,
        threshold_ms=threshold_ms,
        attained=good_window,
        budget_remaining=budget,
        burn_rate_short=burn_short,
        burn_rate_long=_burn(good_long, objective),
        series=series,
        state=classify(good_window, objective, budget, burn_short),
    )


def unavailable(app: LabApplication, reason: str) -> ApplicationSlo:
    return ApplicationSlo(
        application_id=app.application_id,
        display_name=app.display_name,
        namespace=app.namespace,
        service_name=app.frontend.service,
        compliance_window=app.slo.compliance_window,
        state="no_data",
        reason=reason,
        objectives=[],
    )


async def evaluate_application(app: LabApplication, client: PrometheusQuerier, now: float) -> ApplicationSlo:
    policy = app.slo
    # Catalog identifiers forbid quotes and backslashes, so these literal label
    # values need no escaping and remain bound to the declared telemetry source.
    selector = (
        f'{{application="{app.application_id}",namespace="{app.namespace}",'
        f'telemetry_source="{app.telemetry_source}",service="{app.frontend.service}"}}'
    )
    errors = f"{app.signals.errors}{selector}"
    traffic = f"{app.signals.traffic}{selector}"
    # Canonical errors are zero-filled during idle traffic. Filter each historic
    # observation before averaging, so idle zeros cannot certify or dilute SLOs.
    # Both canonical metrics share their non-name labels for default matching.
    observed_errors = f"({errors} and ({traffic} > 0) and ({traffic} < +Inf))"
    latency = f"{app.signals.latency_p95}{selector}"
    # A NaN P95 <= bool threshold would produce a fabricated bad minute. Filter
    # nonfinite/negative values with ordinary comparisons before the bool step.
    observed_latency = f"(({latency} >= 0) and ({latency} < +Inf))"
    good_latency = f"({observed_latency} <= bool {policy.latency_p95_ms / 1000:g})"
    window = policy.compliance_window
    end = math.floor(now)
    start = end - HISTORY_SECONDS
    step = f"{SERIES_STEP_SECONDS}s"
    try:
        results = await asyncio.gather(
            client.query(f"avg_over_time({observed_errors}[{window}:15s])"),
            client.query(f"avg_over_time({observed_errors}[{SHORT_WINDOW}:15s])"),
            client.query(f"avg_over_time({observed_errors}[{LONG_WINDOW}:15s])"),
            client.query(f"avg_over_time({good_latency}[{window}:1m])"),
            client.query(f"avg_over_time({good_latency}[{SHORT_WINDOW}:1m])"),
            client.query(f"avg_over_time({good_latency}[{LONG_WINDOW}:1m])"),
            client.query_range(observed_errors, start, end, step),
            client.query_range(latency, start, end, step),
        )
    except (PrometheusQueryError, ValueError, TypeError):
        return unavailable(app, "Không truy vấn được dữ liệu Prometheus.")

    err_window, err_short, err_long = (_scalar(r) for r in results[0:3])
    lat_window, lat_short, lat_long = (_scalar(r) for r in results[3:6])
    objectives = [
        _objective(
            "availability", policy.availability_objective,
            _complement(err_window), _complement(err_short), _complement(err_long),
            [_complement(v) for v in _series(results[6], start, ratio=True)],
        ),
        _objective(
            "latency", policy.latency_objective, lat_window, lat_short, lat_long,
            [None if v is None else _finite(v * 1000) for v in _series(results[7], start, ratio=False)],
            threshold_ms=policy.latency_p95_ms,
        ),
    ]
    reason = "Đánh giá trên mẫu sẵn có; chưa xác nhận đủ cửa sổ tuân thủ."
    if any(o.attained is None for o in objectives):
        reason = "Thiếu hoặc mơ hồ dữ liệu mục tiêu. " + reason
    elif any(o.burn_rate_short is None or o.burn_rate_long is None for o in objectives):
        reason = "Thiếu dữ liệu tốc độ tiêu hao ngân sách. " + reason
    if any(not o.series or any(v is None for v in o.series) for o in objectives):
        reason += " Lịch sử một giờ có khoảng trống."
    return ApplicationSlo(
        application_id=app.application_id,
        display_name=app.display_name,
        namespace=app.namespace,
        service_name=app.frontend.service,
        compliance_window=window,
        state=overall_state(o.state for o in objectives),
        reason=reason,
        objectives=objectives,
    )

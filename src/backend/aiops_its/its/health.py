"""Per-node health score (0-100) and short-horizon failure forecasts.

Forecasts use the same idea as Prometheus ``predict_linear``: a least-squares
slope (``deriv``) over a sliding window, extrapolated to a fixed threshold.
The thresholds match the alert rules in ``infra/local/prometheus/its_rules.yml``
and the map classification in ``live.py`` so score, forecast and alert never
disagree about what "too hot" or "degraded" means.

Everything here is deterministic and explainable: every score carries the
weighted components it was built from, and every forecast carries its slope.
"""

from __future__ import annotations

import asyncio
import math
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from typing import Any, Literal

import httpx

from aiops_its.its.live import (
    BITRATE_DEGRADED_RATIO,
    FRAME_DROP_DEGRADED_RATIO,
    TEMPERATURE_CRITICAL_C,
    LiveFieldState,
    device_metric_key,
    format_value,
    prometheus_vector,
)
from aiops_its.its.topology import Topology
from aiops_its.platform_kernel.observability import get_logger
from aiops_its.rca.evidence import sanitize_identifier

logger = get_logger("aiops_its.its.health")

Grade = Literal["good", "fair", "poor", "unknown"]
ForecastKind = Literal["overheat", "ups_exhaustion", "lens_degradation"]

# Demo profile: the simulator compresses days of drift into minutes, so the
# horizon is one hour. Prod-like profile: fit over hours, horizon of days.
FORECAST_HORIZON_S = 3600.0
TEMPERATURE_GOOD_C = 45.0
MIN_TEMPERATURE_SLOPE_C_PER_S = 0.005  # 0.3 C/min; below this is sensor noise
BITRATE_GOOD_RATIO = 0.9
FRAME_DROP_GOOD_RATIO = 0.01

# (trend key, PromQL template, label that identifies the node)
TREND_QUERIES: tuple[tuple[str, str, str], ...] = (
    ("temperature_slope", "deriv(its_cabinet_temperature_celsius{%s}[3m])", "cabinet_id"),
    ("battery_slope", "deriv(its_cabinet_ups_battery_ratio{%s}[3m])", "cabinet_id"),
    ("bitrate_slope", "deriv(its_camera_bitrate_kbps{%s}[15m])", "device_id"),
    ("availability", "avg_over_time(its_device_up{%s}[1h])", "device_id"),
)


class FieldTrends:
    """Windowed statistics per node: ``{node_id: {trend_key: value}}``."""

    def __init__(self, values: Mapping[str, Mapping[str, float]]) -> None:
        self.values = {key: dict(value) for key, value in values.items()}

    def value(self, node_id: str, key: str) -> float | None:
        return self.values.get(node_id, {}).get(key)


@dataclass(frozen=True)
class Forecast:
    kind: ForecastKind
    metric: str
    current: float
    threshold: float
    slope_per_second: float
    eta_seconds: float
    message: str


@dataclass(frozen=True)
class ScoreComponent:
    key: str
    label: str
    score: float
    weight: float
    detail: str


@dataclass(frozen=True)
class NodeHealthScore:
    score: int | None
    grade: Grade
    components: tuple[ScoreComponent, ...] = ()
    forecasts: tuple[Forecast, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {
            "score": self.score,
            "grade": self.grade,
            "components": [asdict(item) for item in self.components],
            "forecasts": [asdict(item) for item in self.forecasts],
        }


def format_eta(seconds: float) -> str:
    if seconds < 90:
        return f"{round(seconds)} giây"
    if seconds < 5400:
        return f"{round(seconds / 60)} phút"
    if seconds < 48 * 3600:
        return f"{round(seconds / 3600, 1):g} giờ"
    return f"{round(seconds / 86400, 1):g} ngày"


def _ramp(value: float, good: float, bad: float) -> float:
    """100 at ``good``, 0 at ``bad``, linear in between (either direction)."""
    if good == bad:
        return 100.0 if value == good else 0.0
    ratio = (value - bad) / (good - bad)
    return round(max(0.0, min(1.0, ratio)) * 100.0, 1)


def _grade(score: int) -> Grade:
    if score >= 80:
        return "good"
    if score >= 50:
        return "fair"
    return "poor"


def forecasts_for(
    topology: Topology,
    live: LiveFieldState,
    trends: FieldTrends,
    node_id: str,
    *,
    horizon_seconds: float = FORECAST_HORIZON_S,
) -> tuple[Forecast, ...]:
    """Thresholds the node is on track to cross within the horizon, soonest first."""
    node = topology.node(node_id)
    get = lambda metric: live.value(node_id, metric)
    found: list[Forecast] = []

    if node.kind == "cabinet":
        temp, slope = get("its_cabinet_temperature_celsius"), trends.value(node_id, "temperature_slope")
        if temp is not None and slope is not None and slope >= MIN_TEMPERATURE_SLOPE_C_PER_S and temp < TEMPERATURE_CRITICAL_C:
            eta = (TEMPERATURE_CRITICAL_C - temp) / slope
            found.append(
                Forecast(
                    kind="overheat",
                    metric="its_cabinet_temperature_celsius",
                    current=temp,
                    threshold=TEMPERATURE_CRITICAL_C,
                    slope_per_second=slope,
                    eta_seconds=eta,
                    message=(
                        f"Dự báo quá nhiệt {TEMPERATURE_CRITICAL_C:.0f}°C sau ~{format_eta(eta)} "
                        f"(đang tăng {slope * 60:.1f}°C/phút)"
                    ),
                )
            )
        mains, battery = get("its_cabinet_power_supply_ok"), get("its_cabinet_ups_battery_ratio")
        drain = trends.value(node_id, "battery_slope")
        if mains == 0 and battery is not None and battery > 0 and drain is not None and drain < 0:
            eta = battery / -drain
            found.append(
                Forecast(
                    kind="ups_exhaustion",
                    metric="its_cabinet_ups_battery_ratio",
                    current=battery,
                    threshold=0.0,
                    slope_per_second=drain,
                    eta_seconds=eta,
                    message=f"Dự báo UPS cạn sau ~{format_eta(eta)} — thiết bị phía sau sẽ mất nguồn",
                )
            )

    elif node.kind == "device" and get("its_device_up") == 1:
        bitrate, baseline = get("its_camera_bitrate_kbps"), get("its_camera_bitrate_baseline_kbps")
        slope = trends.value(node_id, "bitrate_slope")
        if bitrate is not None and baseline and slope is not None and slope < 0:
            threshold = BITRATE_DEGRADED_RATIO * baseline
            if bitrate > threshold:
                eta = (bitrate - threshold) / -slope
                found.append(
                    Forecast(
                        kind="lens_degradation",
                        metric="its_camera_bitrate_kbps",
                        current=bitrate,
                        threshold=threshold,
                        slope_per_second=slope,
                        eta_seconds=eta,
                        message=(
                            f"Dự báo bitrate xuống dưới {BITRATE_DEGRADED_RATIO * 100:.0f}% chuẩn sau "
                            f"~{format_eta(eta)} — lên lịch vệ sinh ống kính"
                        ),
                    )
                )

    return tuple(sorted((item for item in found if item.eta_seconds <= horizon_seconds), key=lambda item: item.eta_seconds))


def _trend_component(
    forecasts: tuple[Forecast, ...], horizon_seconds: float, weight: float, *, breached: str | None = None
) -> ScoreComponent:
    # A threshold already crossed is the worst trend, not "no forecast": the
    # score must never improve at the moment a forecast comes true.
    if breached:
        return ScoreComponent("trend", "Xu hướng", 0.0, weight, f"Đã vượt ngưỡng: {breached}")
    if not forecasts:
        return ScoreComponent("trend", "Xu hướng", 100.0, weight, "Không có dự báo sự cố")
    soonest = forecasts[0]
    return ScoreComponent(
        "trend", "Xu hướng", _ramp(soonest.eta_seconds, horizon_seconds, 0.0), weight, soonest.message
    )


def score_node(
    topology: Topology,
    live: LiveFieldState,
    trends: FieldTrends,
    node_id: str,
    *,
    horizon_seconds: float = FORECAST_HORIZON_S,
) -> NodeHealthScore:
    node = topology.node(node_id)
    get = lambda metric: live.value(node_id, metric)
    health, _ = live.health(topology, node_id)
    if health == "unknown":
        return NodeHealthScore(score=None, grade="unknown")
    forecasts = forecasts_for(topology, live, trends, node_id, horizon_seconds=horizon_seconds)
    if health == "offline":
        state = ScoreComponent("state", "Trạng thái", 0.0, 1.0, "Không hoạt động")
        return NodeHealthScore(score=0, grade="poor", components=(state,), forecasts=forecasts)

    components: list[ScoreComponent] = []
    if node.kind == "cabinet":
        mains, battery = get("its_cabinet_power_supply_ok"), get("its_cabinet_ups_battery_ratio")
        if mains == 1:
            components.append(ScoreComponent("power", "Nguồn điện", 100.0, 0.35, "Nguồn lưới ổn định"))
        else:
            charge = battery or 0.0
            components.append(
                ScoreComponent("power", "Nguồn điện", round(charge * 50.0, 1), 0.35, f"Chạy UPS, còn {charge * 100:.0f}%")
            )
        temp = get("its_cabinet_temperature_celsius")
        if temp is not None:
            components.append(
                ScoreComponent("thermal", "Nhiệt độ", _ramp(temp, TEMPERATURE_GOOD_C, TEMPERATURE_CRITICAL_C), 0.35, f"{temp:.1f}°C")
            )
        fan = get("its_cabinet_fan_rpm")
        if fan is not None:
            components.append(
                ScoreComponent(
                    "cooling", "Tản nhiệt", 100.0 if fan > 0 else 0.0, 0.1, f"{fan:.0f} rpm" if fan > 0 else "Quạt ngừng quay"
                )
            )
        overheated = temp is not None and temp >= TEMPERATURE_CRITICAL_C
        breached = f"nhiệt độ ≥ {TEMPERATURE_CRITICAL_C:.0f}°C" if overheated else None
        components.append(_trend_component(forecasts, horizon_seconds, 0.2, breached=breached))

    elif node.kind == "device":
        availability = trends.value(node_id, "availability")
        if availability is None:
            availability = get("its_device_up") or 0.0
        components.append(
            ScoreComponent("availability", "Độ sẵn sàng", _ramp(availability, 1.0, 0.0), 0.4, f"{availability * 100:.1f}% online (1h)")
        )
        bitrate, baseline = get("its_camera_bitrate_kbps"), get("its_camera_bitrate_baseline_kbps")
        if bitrate is not None and baseline:
            ratio = bitrate / baseline
            components.append(
                ScoreComponent(
                    "image", "Chất lượng hình", _ramp(ratio, BITRATE_GOOD_RATIO, BITRATE_DEGRADED_RATIO), 0.3, f"Bitrate {ratio * 100:.0f}% chuẩn"
                )
            )
        drop = get("its_camera_frame_drop_ratio")
        if drop is not None:
            components.append(
                ScoreComponent(
                    "frames", "Khung hình", _ramp(drop, FRAME_DROP_GOOD_RATIO, FRAME_DROP_DEGRADED_RATIO), 0.15, f"Rớt {drop * 100:.1f}%"
                )
            )
        measured = [
            (metric, get(device_metric_key(metric.key)))
            for metric in (node.type_spec.metrics if node.type_spec is not None else ())
            if metric.meaning == "device_health"
        ]
        measured = [(metric, value) for metric, value in measured if value is not None]
        for metric, value in measured:
            components.append(
                ScoreComponent(
                    f"metric:{metric.key}",
                    metric.label_vi,
                    _ramp(value, metric.warning, metric.critical),
                    0.45 / len(measured),
                    f"{format_value(value)}{metric.unit}",
                )
            )

        if bitrate is not None:
            degraded = baseline and bitrate <= BITRATE_DEGRADED_RATIO * baseline
            breached = f"bitrate ≤ {BITRATE_DEGRADED_RATIO * 100:.0f}% chuẩn" if degraded else None
            components.append(_trend_component(forecasts, horizon_seconds, 0.15, breached=breached))

    else:
        components.append(ScoreComponent("state", "Trạng thái", 100.0, 1.0, "Hoạt động"))

    total_weight = sum(item.weight for item in components)
    score = round(sum(item.score * item.weight for item in components) / total_weight)
    return NodeHealthScore(score=score, grade=_grade(score), components=tuple(components), forecasts=forecasts)


async def query_trends(
    prometheus_url: str,
    *,
    site_id: str | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    timeout_seconds: float = 5.0,
) -> FieldTrends:
    """Windowed slope/availability per node; a failed query only drops its trend."""
    selector = f'site="{sanitize_identifier(site_id)}"' if site_id else ""
    kwargs: dict[str, Any] = {"timeout": timeout_seconds}
    if transport is not None:
        kwargs["transport"] = transport
    values: dict[str, dict[str, float]] = {}
    async with httpx.AsyncClient(**kwargs) as client:

        async def run(template: str) -> list[dict[str, Any]]:
            response = await client.get(
                f"{prometheus_url.rstrip('/')}/api/v1/query", params={"query": template % selector}
            )
            response.raise_for_status()
            return prometheus_vector(response.json())

        results = await asyncio.gather(*(run(template) for _, template, _ in TREND_QUERIES), return_exceptions=True)
    for (key, _, label), result in zip(TREND_QUERIES, results):
        if isinstance(result, BaseException):
            logger.warning(f"ITS trend query {key} failed: {result}")
            continue
        for series in result:
            node_id = str((series.get("metric") or {}).get(label) or "")
            try:
                value = float((series.get("value") or [None, None])[1])
            except (TypeError, ValueError):
                continue
            if node_id and math.isfinite(value):
                values.setdefault(node_id, {})[key] = value
    return FieldTrends(values)

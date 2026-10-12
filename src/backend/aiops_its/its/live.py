"""Live ITS field state from Prometheus and deterministic per-node health.

Shared by the RCA TOPOLOGY evidence and the live map API so both classify a
node identically (e.g. "mains lost, on UPS" is degraded, not offline).
"""

from __future__ import annotations

from collections.abc import Mapping
import math
from typing import Any, Literal

import httpx

from aiops_its.its.topology import Topology
from aiops_its.rca.evidence import sanitize_identifier

Health = Literal["online", "degraded", "critical", "offline", "unknown"]

# Stress fleet (14,000 devices) exports several series per device. Bound
# the complete response instead of silently classifying only its first rows.
MAX_LIVE_SERIES = 250_000


def prometheus_vector(payload: Any) -> list[dict[str, Any]]:
    """Validate a complete vector before allocating node state from it."""
    if not isinstance(payload, dict) or payload.get("status") != "success":
        raise ValueError("Prometheus query failed")
    data = payload.get("data")
    if not isinstance(data, dict) or not isinstance(data.get("result"), list):
        raise ValueError("Invalid Prometheus vector response")
    if data.get("resultType") != "vector":
        raise ValueError("Invalid Prometheus result type: expected vector")
    results = data["result"]
    if len(results) > MAX_LIVE_SERIES:
        raise ValueError(f"Prometheus series limit exceeded ({len(results)} > {MAX_LIVE_SERIES})")
    if any(not isinstance(item, dict) for item in results):
        raise ValueError("Invalid Prometheus vector series")
    return results

LIVE_METRICS = (
    "its_device_up",
    "its_switch_up",
    "its_uplink_up",
    "its_cabinet_power_supply_ok",
    "its_cabinet_ups_battery_ratio",
    "its_cabinet_temperature_celsius",
    "its_cabinet_fan_rpm",
    "its_switch_port_poe_watts",
    "its_camera_bitrate_kbps",
    "its_camera_bitrate_baseline_kbps",
    "its_camera_fps",
    "its_camera_frame_drop_ratio",
    "its_device_metric",
    "its_device_host_reachable",
    "its_cabinet_telemetry_up",
)

TEMPERATURE_WARNING_C = 55.0
TEMPERATURE_CRITICAL_C = 65.0
BITRATE_DEGRADED_RATIO = 0.6
FRAME_DROP_DEGRADED_RATIO = 0.1

DEVICE_METRIC = "its_device_metric"


def device_metric_key(key: str) -> str:
    """Sample key of one catalog metric inside ``LiveFieldState`` (one series per metric label)."""
    return f"{DEVICE_METRIC}:{key}"


def format_value(value: float) -> str:
    return f"{round(value, 2):g}"


def _node_key(metric: str, labels: Mapping[str, str]) -> str | None:
    if metric.startswith("its_cabinet_"):
        return labels.get("cabinet_id")
    if metric == "its_switch_up":
        return labels.get("switch_id")
    if metric == "its_uplink_up":
        return labels.get("uplink_id")
    return labels.get("device_id")


class LiveFieldState:
    def __init__(
        self,
        samples: Mapping[str, Mapping[str, float]],
        measured_at: Mapping[str, Mapping[str, float]] | None = None,
    ) -> None:
        # {node_id: {metric_name: value}}
        self.samples = {key: dict(value) for key, value in samples.items()}
        # {node_id: {metric_name: raw collector measurement epoch-seconds}}.
        # Optional and backwards compatible: existing callers/fixtures that
        # construct LiveFieldState with only ``samples`` keep working
        # unchanged, they simply get no freshness/measurement-identity
        # information (measurement_id/is_fresh report "unknown").
        self._measured_at = {key: dict(value) for key, value in (measured_at or {}).items()}

    def value(self, node_id: str, metric: str) -> float | None:
        return self.samples.get(node_id, {}).get(metric)

    def measurement_id(self, node_id: str) -> str | None:
        """Fingerprint of the exact underlying collector measurement(s) for ``node_id``.

        Built from the *raw* per-metric measurement timestamps (not this
        query's own evaluation time), so two queries that happen to re-read
        the same, unchanged scrape produce the same id -- letting a caller
        tell "same measurement observed twice" apart from "genuinely new
        observation". Returns ``None`` when no measurement timestamps are
        known for this node (e.g. legacy construction without
        ``measured_at``), which callers must treat as "unknown", never as
        "fresh".
        """
        ts_map = self._measured_at.get(node_id)
        if not ts_map:
            return None
        return ",".join(f"{metric}={ts:.3f}" for metric, ts in sorted(ts_map.items()))

    def is_fresh(self, node_id: str, now: float, max_age: float) -> bool:
        """Whether the most recent known raw measurement for ``node_id`` is within ``max_age`` of ``now``."""
        ts_map = self._measured_at.get(node_id)
        if not ts_map:
            return False
        newest = max(ts_map.values())
        return 0 <= (now - newest) <= max_age

    def is_failing(self, topology: Topology, node_id: str) -> str | None:
        """Short failure description when a node is observed failing."""
        node = topology.node(node_id)
        if node.kind == "cabinet":
            mains = self.value(node_id, "its_cabinet_power_supply_ok")
            if mains == 0:
                battery = self.value(node_id, "its_cabinet_ups_battery_ratio")
                if battery is not None and battery <= 0:
                    return "mains lost, UPS exhausted"
                return f"mains lost, on UPS ({(battery or 0) * 100:.0f}%)"
            return None
        if node.kind == "switch" and self.value(node_id, "its_switch_up") == 0:
            return "switch unreachable"
        if node.kind == "uplink" and self.value(node_id, "its_uplink_up") == 0:
            return "uplink down"
        if node.kind == "device" and self.value(node_id, "its_device_up") == 0:
            return "device unreachable"
        if node.kind == "device" and self.value(node_id, "its_device_up") == 1:
            reasons, critical = self.metric_reasons(topology, node_id)
            if critical:
                return "; ".join(reasons)
        return None

    def metric_reasons(self, topology: Topology, node_id: str) -> tuple[list[str], bool]:
        """Reasons for catalog metrics past their thresholds, and whether any is critical."""
        node = topology.node(node_id)
        reasons: list[str] = []
        breached = False
        for metric in node.type_spec.metrics if node.type_spec is not None else ():
            if metric.meaning == "environment":
                continue  # A measured environmental hazard does not mean this sensor is broken.
            value = self.value(node_id, device_metric_key(metric.key))
            if value is None:
                continue
            level = metric.level(value)
            if level == "critical":
                breached = True
                reasons.append(
                    f"{metric.label_vi} {format_value(value)}{metric.unit} "
                    f"(ngưỡng {format_value(metric.critical)}{metric.unit})"
                )
            elif level == "warning":
                reasons.append(
                    f"Cảnh báo: {metric.label_vi} {format_value(value)}{metric.unit} "
                    f"(ngưỡng {format_value(metric.warning)}{metric.unit})"
                )
        return reasons, breached

    def health(self, topology: Topology, node_id: str) -> tuple[Health, list[str]]:
        """Map-facing health with operator-readable (Vietnamese) reasons."""
        node = topology.node(node_id)
        get = lambda metric: self.value(node_id, metric)  # noqa: E731
        if node.kind == "cabinet":
            mains, battery = get("its_cabinet_power_supply_ok"), get("its_cabinet_ups_battery_ratio")
            temp, fan = get("its_cabinet_temperature_celsius"), get("its_cabinet_fan_rpm")
            if get("its_cabinet_telemetry_up") == 0:
                return "unknown", ["Mất telemetry bộ giám sát tủ (nguồn/nhiệt không xác định)"]
            if mains is None:
                return "unknown", ["Chưa có telemetry"]
            reasons: list[str] = []
            level: Health = "online"
            if mains == 0:
                if battery is not None and battery <= 0:
                    return "offline", ["Mất nguồn lưới, UPS đã cạn"]
                level = "degraded"
                reasons.append(f"Mất nguồn lưới, đang chạy UPS ({(battery or 0) * 100:.0f}%)")
            if temp is not None and temp > TEMPERATURE_CRITICAL_C:
                level = "critical"
                reasons.append(f"Nhiệt độ nguy hiểm {temp:.1f}°C")
            elif temp is not None and temp > TEMPERATURE_WARNING_C:
                level = "degraded" if level == "online" else level
                reasons.append(f"Nhiệt độ cao {temp:.1f}°C")
            if mains == 1 and fan is not None and fan <= 0:
                level = "degraded" if level == "online" else level
                reasons.append("Quạt tản nhiệt ngừng quay")
            return level, reasons
        if node.kind in ("switch", "uplink"):
            up = get("its_switch_up" if node.kind == "switch" else "its_uplink_up")
            if up is None:
                return "unknown", ["Chưa có telemetry"]
            if up == 0:
                return "offline", ["Switch không phản hồi" if node.kind == "switch" else "Uplink mất kết nối"]
            return "online", []
        if node.kind == "device":
            up = get("its_device_up")
            if up is None:
                return "unknown", ["Chưa có telemetry"]
            if up == 0:
                host = get("its_device_host_reachable")
                if host == 1:
                    return "offline", ["Mất luồng video/dịch vụ, thiết bị vẫn phản hồi mạng (nghi treo firmware)"]
                if host == 0:
                    return "offline", ["Thiết bị không phản hồi mạng (nghi mất nguồn/cáp)"]
                return "offline", ["Mất tín hiệu RTSP/ping"]
            reasons = []
            bitrate, baseline = get("its_camera_bitrate_kbps"), get("its_camera_bitrate_baseline_kbps")
            if bitrate is not None and baseline and bitrate < BITRATE_DEGRADED_RATIO * baseline:
                reasons.append(f"Bitrate còn {bitrate / baseline * 100:.0f}% so với chuẩn")
            drop = get("its_camera_frame_drop_ratio")
            if drop is not None and drop > FRAME_DROP_DEGRADED_RATIO:
                reasons.append(f"Rớt khung hình {drop * 100:.1f}%")
            metric_reasons, breached = self.metric_reasons(topology, node_id)
            # Availability is independent of the meaning of a measured value.
            missing = [
                m.label_vi for m in (node.type_spec.metrics if node.type_spec else ())
                if get(device_metric_key(m.key)) is None
            ]
            if missing:
                return "unknown", ["Thiếu dữ liệu đo: " + ", ".join(missing), *metric_reasons]
            degraded = bool(reasons) or breached
            return ("degraded" if degraded else "online"), reasons + metric_reasons
        return "unknown", []

    def describe(self, topology: Topology, node_id: str) -> str:
        node = topology.node(node_id)
        get = lambda metric: self.value(node_id, metric)  # noqa: E731
        if node.kind == "cabinet":
            mains, battery = get("its_cabinet_power_supply_ok"), get("its_cabinet_ups_battery_ratio")
            temp, fan = get("its_cabinet_temperature_celsius"), get("its_cabinet_fan_rpm")
            parts = [
                "mains=" + ("n/a" if mains is None else ("OK" if mains else "LOST")),
                "ups=" + ("n/a" if battery is None else f"{battery * 100:.0f}%"),
                "temp=" + ("n/a" if temp is None else f"{temp:.1f}C"),
                "fan=" + ("n/a" if fan is None else f"{fan:.0f}rpm"),
            ]
            if get("its_cabinet_telemetry_up") == 0:
                parts.append("monitor=SILENT")
        elif node.kind in ("switch", "uplink"):
            metric = "its_switch_up" if node.kind == "switch" else "its_uplink_up"
            up = get(metric)
            parts = ["state=" + ("n/a" if up is None else ("UP" if up else "DOWN"))]
        else:
            up = get("its_device_up")
            parts = ["state=" + ("n/a" if up is None else ("UP" if up else "DOWN"))]
            host = get("its_device_host_reachable")
            if up == 0 and host is not None:
                parts.append("host=" + ("ALIVE" if host else "SILENT"))
            poe = get("its_switch_port_poe_watts")
            if poe is not None:
                parts.append(f"poe={poe:.1f}W")
            bitrate, baseline = get("its_camera_bitrate_kbps"), get("its_camera_bitrate_baseline_kbps")
            if bitrate is not None:
                ratio = f" ({bitrate / baseline * 100:.0f}% of baseline)" if baseline else ""
                parts.append(f"bitrate={bitrate:.0f}kbps{ratio}")
            for metric in node.type_spec.metrics if node.type_spec is not None else ():
                value = get(device_metric_key(metric.key))
                if value is not None:
                    parts.append(f"{metric.key}={format_value(value)}{metric.unit} [{metric.meaning}]")
        label = f"{node.kind}/{node.device_type}" if node.device_type else node.kind
        return f"{node.id} [{label}] " + " ".join(parts)


async def query_live_state(
    prometheus_url: str,
    *,
    site_id: str | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    timeout_seconds: float = 5.0,
) -> LiveFieldState:
    """One bounded instant query for all ITS node metrics (optionally one site)."""
    selector = '__name__=~"%s"' % "|".join(LIVE_METRICS)
    if site_id:
        selector += ',site="%s"' % sanitize_identifier(site_id)
    kwargs: dict[str, Any] = {"timeout": timeout_seconds}
    if transport is not None:
        kwargs["transport"] = transport
    base_url = f"{prometheus_url.rstrip('/')}/api/v1/query"
    async with httpx.AsyncClient(**kwargs) as client:
        response = await client.get(base_url, params={"query": "{%s}" % selector})
        response.raise_for_status()
        results = prometheus_vector(response.json())

        # Bounded companion query for the RAW collector measurement
        # timestamp of each series (PromQL's ``timestamp()`` function),
        # distinct from this request's own evaluation time -- the same
        # concept as Task 2's freshness handling. Best-effort: if it fails
        # (older Prometheus, network hiccup) we fall back to no
        # measurement-identity/freshness information rather than failing
        # the whole live query.
        measured_at: dict[str, dict[str, float]] = {}
        try:
            ts_response = await client.get(
                base_url, params={"query": "timestamp({%s})" % selector}
            )
            ts_response.raise_for_status()
            ts_payload = ts_response.json()
        except httpx.HTTPError:
            ts_results = []
        else:
            # Validation/overflow cannot be treated as a successful partial
            # timestamp response. HTTP failures still use the legacy fallback.
            ts_results = prometheus_vector(ts_payload)

    samples: dict[str, dict[str, float]] = {}
    for result in results:
        labels = {str(k): str(v) for k, v in (result.get("metric") or {}).items()}
        metric = labels.get("__name__", "")
        if metric == DEVICE_METRIC:
            metric = device_metric_key(labels.get("metric", ""))
        node_id = _node_key(metric, labels)
        try:
            value = float((result.get("value") or [None, None])[1])
        except (TypeError, ValueError):
            continue
        if node_id and math.isfinite(value):
            samples.setdefault(node_id, {})[metric] = value

    for result in ts_results:
        labels = {str(k): str(v) for k, v in (result.get("metric") or {}).items()}
        metric = labels.get("__name__", "")
        if metric == DEVICE_METRIC:
            metric = device_metric_key(labels.get("metric", ""))
        node_id = _node_key(metric, labels)
        try:
            raw_ts = float((result.get("value") or [None, None])[1])
        except (TypeError, ValueError):
            continue
        if node_id and math.isfinite(raw_ts):
            measured_at.setdefault(node_id, {})[metric] = raw_ts

    return LiveFieldState(samples, measured_at=measured_at)

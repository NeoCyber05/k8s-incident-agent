"""Live ITS field state from Prometheus and deterministic per-node health.

Shared by the RCA TOPOLOGY evidence and the live map API so both classify a
node identically (e.g. "mains lost, on UPS" is degraded, not offline).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal

import httpx

from aiops_its.its.topology import Topology
from aiops_its.rca.evidence import sanitize_identifier

Health = Literal["online", "degraded", "critical", "offline", "unknown"]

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
)

TEMPERATURE_WARNING_C = 55.0
TEMPERATURE_CRITICAL_C = 65.0
BITRATE_DEGRADED_RATIO = 0.6
FRAME_DROP_DEGRADED_RATIO = 0.1


def _node_key(metric: str, labels: Mapping[str, str]) -> str | None:
    if metric.startswith("its_cabinet_"):
        return labels.get("cabinet_id")
    if metric == "its_switch_up":
        return labels.get("switch_id")
    if metric == "its_uplink_up":
        return labels.get("uplink_id")
    return labels.get("device_id")


class LiveFieldState:
    def __init__(self, samples: Mapping[str, Mapping[str, float]]) -> None:
        # {node_id: {metric_name: value}}
        self.samples = {key: dict(value) for key, value in samples.items()}

    def value(self, node_id: str, metric: str) -> float | None:
        return self.samples.get(node_id, {}).get(metric)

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
        return None

    def health(self, topology: Topology, node_id: str) -> tuple[Health, list[str]]:
        """Map-facing health with operator-readable (Vietnamese) reasons."""
        node = topology.node(node_id)
        get = lambda metric: self.value(node_id, metric)  # noqa: E731
        if node.kind == "cabinet":
            mains, battery = get("its_cabinet_power_supply_ok"), get("its_cabinet_ups_battery_ratio")
            temp, fan = get("its_cabinet_temperature_celsius"), get("its_cabinet_fan_rpm")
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
                return "offline", ["Mất tín hiệu RTSP/ping"]
            reasons = []
            bitrate, baseline = get("its_camera_bitrate_kbps"), get("its_camera_bitrate_baseline_kbps")
            if bitrate is not None and baseline and bitrate < BITRATE_DEGRADED_RATIO * baseline:
                reasons.append(f"Bitrate còn {bitrate / baseline * 100:.0f}% so với chuẩn")
            drop = get("its_camera_frame_drop_ratio")
            if drop is not None and drop > FRAME_DROP_DEGRADED_RATIO:
                reasons.append(f"Rớt khung hình {drop * 100:.1f}%")
            return ("degraded" if reasons else "online"), reasons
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
        elif node.kind in ("switch", "uplink"):
            metric = "its_switch_up" if node.kind == "switch" else "its_uplink_up"
            up = get(metric)
            parts = ["state=" + ("n/a" if up is None else ("UP" if up else "DOWN"))]
        else:
            up = get("its_device_up")
            parts = ["state=" + ("n/a" if up is None else ("UP" if up else "DOWN"))]
            poe = get("its_switch_port_poe_watts")
            if poe is not None:
                parts.append(f"poe={poe:.1f}W")
            bitrate, baseline = get("its_camera_bitrate_kbps"), get("its_camera_bitrate_baseline_kbps")
            if bitrate is not None:
                ratio = f" ({bitrate / baseline * 100:.0f}% of baseline)" if baseline else ""
                parts.append(f"bitrate={bitrate:.0f}kbps{ratio}")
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
    async with httpx.AsyncClient(**kwargs) as client:
        response = await client.get(
            f"{prometheus_url.rstrip('/')}/api/v1/query", params={"query": "{%s}" % selector}
        )
        response.raise_for_status()
        results = response.json().get("data", {}).get("result", [])
    samples: dict[str, dict[str, float]] = {}
    for result in results[:2000]:
        labels = {str(k): str(v) for k, v in (result.get("metric") or {}).items()}
        metric = labels.get("__name__", "")
        node_id = _node_key(metric, labels)
        try:
            value = float((result.get("value") or [None, None])[1])
        except (TypeError, ValueError):
            continue
        if node_id:
            samples.setdefault(node_id, {})[metric] = value
    return LiveFieldState(samples)

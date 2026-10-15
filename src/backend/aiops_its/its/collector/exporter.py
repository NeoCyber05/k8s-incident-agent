"""Prometheus exposition of the latest ITS field snapshot.

Metric contract (see its-iot-integration-plan.md §4.2): units in names, a
bounded label set, and static metadata only on ``its_device_info`` so model or
geo attributes never multiply time-series cardinality.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
import threading

from prometheus_client import CollectorRegistry
from prometheus_client.core import GaugeMetricFamily, Metric

from aiops_its.its.readings import FieldSnapshot
from aiops_its.its.topology import Topology

_DEVICE_LABELS = ["device_id", "device_type", "device_family", "site", "cabinet_id", "switch_id"]
_CAMERA_LABELS = ["device_id", "site", "cabinet_id"]
_CABINET_LABELS = ["cabinet_id", "site"]
_CUSTOM_LABELS = ["device_id", "device_type", "site", "cabinet_id", "metric"]
# label_vi/unit ride along so alert summaries are readable; they change only when the catalog does.
_THRESHOLD_LABELS = ["device_id", "device_type", "site", "metric", "label_vi", "unit", "level", "direction", "meaning"]


class FieldMetricsCollector:
    """Exports one collector's snapshot.

    ``telemetry_source`` restricts the export to the sites that collector owns
    (``simulator`` or ``real``) so two collectors never emit the same series.
    """

    def __init__(self, topology: Topology, source_name: str, *, telemetry_source: str | None = None) -> None:
        self.topology = topology
        self.source_name = source_name
        self.telemetry_source = telemetry_source
        self._lock = threading.Lock()
        self._snapshot: FieldSnapshot | None = None
        self._last_poll: float | None = None

    def update(self, snapshot: FieldSnapshot) -> None:
        with self._lock:
            self._snapshot = snapshot
            self._last_poll = snapshot.taken_at

    def collect(self) -> Iterator[Metric]:
        with self._lock:
            snapshot = self._snapshot
            last_poll = self._last_poll
        topology = self.topology
        if self.telemetry_source is not None:
            topology = topology.restricted_to_source(self.telemetry_source)
            if snapshot is not None:
                snapshot = _only_sites(snapshot, set(topology.sites_by_source(self.telemetry_source)))

        info = GaugeMetricFamily(
            "its_device_info",
            "Static ITS device metadata from the topology (value is always 1).",
            labels=["device_id", "device_type", "model", "installed_at", "heading"],
        )
        for node in topology.devices():
            info.add_metric(
                [
                    node.id,
                    node.device_type or "unknown",
                    str(node.attributes.get("model", "")),
                    str(node.attributes.get("installed_at", "")),
                    str(node.attributes.get("heading", "")),
                ],
                1,
            )
        yield info

        thresholds = GaugeMetricFamily(
            "its_device_metric_threshold",
            "Catalog threshold of a device metric; alert rules compare its_device_metric against it.",
            labels=_THRESHOLD_LABELS,
        )
        for node in topology.devices():
            for metric in node.type_spec.metrics if node.type_spec is not None else ():
                for level, value in (("warning", metric.warning), ("critical", metric.critical)):
                    thresholds.add_metric(
                        [node.id, node.device_type or "unknown", node.site_id, metric.key,
                         metric.label_vi, metric.unit, level, metric.direction, metric.meaning],
                        value,
                    )
        yield thresholds

        poll = GaugeMetricFamily(
            "its_collector_last_poll_timestamp_seconds",
            "Unix time of the last successful device poll.",
            labels=["source"],
        )
        if last_poll is not None:
            poll.add_metric([self.source_name], last_poll)
        yield poll

        if snapshot is None:
            return

        up = GaugeMetricFamily("its_device_up", "Device reachable (1) or not (0).", labels=_DEVICE_LABELS)
        poe = GaugeMetricFamily(
            "its_switch_port_poe_watts",
            "PoE power drawn on the switch port feeding the device.",
            labels=["switch_id", "port", "device_id", "cabinet_id", "site"],
        )
        bitrate = GaugeMetricFamily("its_camera_bitrate_kbps", "Camera stream bitrate.", labels=_CAMERA_LABELS)
        baseline = GaugeMetricFamily(
            "its_camera_bitrate_baseline_kbps",
            "Commissioned camera bitrate used as the degradation reference.",
            labels=_CAMERA_LABELS,
        )
        fps = GaugeMetricFamily("its_camera_fps", "Camera frames per second.", labels=_CAMERA_LABELS)
        drop = GaugeMetricFamily(
            "its_camera_frame_drop_ratio", "Fraction of dropped frames (0-1).", labels=_CAMERA_LABELS
        )
        host = GaugeMetricFamily(
            "its_device_host_reachable",
            "Real devices: host still answers (1) although its service may be down, or is silent (0).",
            labels=_CAMERA_LABELS,
        )
        latency = GaugeMetricFamily(
            "its_camera_rtsp_response_latency_seconds",
            "RTSP OPTIONS request/response round-trip latency; absent when no valid "
            "authenticated measurement is available (decoupled from stream health).",
            labels=_CAMERA_LABELS,
        )
        latency_observed = GaugeMetricFamily(
            "its_camera_rtsp_latency_observed_at_timestamp_seconds",
            "Unix time of the last successful RTSP latency measurement.",
            labels=_CAMERA_LABELS,
        )
        custom = GaugeMetricFamily(
            "its_device_metric", "Catalog-declared device metric (see its_device_metric_threshold).", labels=_CUSTOM_LABELS
        )
        families = {node.id: node.family or "generic" for node in topology.devices()}
        for device in snapshot.devices:
            up.add_metric(
                [device.device_id, device.device_type, families.get(device.device_id, "generic"),
                 device.site, device.cabinet_id, device.switch_id],
                1.0 if device.up else 0.0,
            )
            poe.add_metric(
                [device.switch_id, device.port, device.device_id, device.cabinet_id, device.site],
                device.poe_watts,
            )
            camera_labels = [device.device_id, device.site, device.cabinet_id]
            if device.baseline_bitrate_kbps is not None:
                baseline.add_metric(camera_labels, device.baseline_bitrate_kbps)
            if device.bitrate_kbps is not None:
                bitrate.add_metric(camera_labels, device.bitrate_kbps)
            if device.fps is not None:
                fps.add_metric(camera_labels, device.fps)
            if device.frame_drop_ratio is not None:
                drop.add_metric(camera_labels, device.frame_drop_ratio)
            if device.host_reachable is not None:
                host.add_metric(camera_labels, 1.0 if device.host_reachable else 0.0)
            if device.rtsp_response_latency_seconds is not None:
                latency.add_metric(camera_labels, device.rtsp_response_latency_seconds)
            if device.rtsp_latency_observed_at is not None:
                latency_observed.add_metric(camera_labels, device.rtsp_latency_observed_at)
            node = topology.get(device.device_id)
            spec = node.type_spec if node is not None else None
            for key, value in device.metrics.items():
                if spec is not None and spec.metric(key) is not None:
                    custom.add_metric([device.device_id, device.device_type, device.site, device.cabinet_id, key], value)
        yield from (up, poe, bitrate, baseline, fps, drop, host, latency, latency_observed, custom)

        power = GaugeMetricFamily(
            "its_cabinet_power_supply_ok", "Mains (grid) supply present (1) or lost (0).", labels=_CABINET_LABELS
        )
        battery = GaugeMetricFamily(
            "its_cabinet_ups_battery_ratio", "Remaining UPS charge (0-1).", labels=_CABINET_LABELS
        )
        temperature = GaugeMetricFamily(
            "its_cabinet_temperature_celsius", "Cabinet internal temperature.", labels=_CABINET_LABELS
        )
        fan = GaugeMetricFamily("its_cabinet_fan_rpm", "Cabinet cooling fan speed.", labels=_CABINET_LABELS)
        telemetry_up = GaugeMetricFamily(
            "its_cabinet_telemetry_up",
            "Cabinet monitor reporting (1) or silent (0); while 0 the cabinet's sensor series are withheld.",
            labels=_CABINET_LABELS,
        )
        for cabinet in snapshot.cabinets:
            labels = [cabinet.cabinet_id, cabinet.site]
            telemetry_up.add_metric(labels, 1.0 if cabinet.reachable else 0.0)
            if not cabinet.reachable:
                # Last known values would be stale; absent series keep power/heat rules from misfiring.
                continue
            power.add_metric(labels, 1.0 if cabinet.power_supply_ok else 0.0)
            battery.add_metric(labels, cabinet.ups_battery_ratio)
            temperature.add_metric(labels, cabinet.temperature_celsius)
            fan.add_metric(labels, cabinet.fan_rpm)
        yield from (power, battery, temperature, fan, telemetry_up)

        switch_up = GaugeMetricFamily(
            "its_switch_up", "Switch reachable (1) or not (0).", labels=["switch_id", "cabinet_id", "site"]
        )
        for switch in snapshot.switches:
            switch_up.add_metric([switch.switch_id, switch.cabinet_id, switch.site], 1.0 if switch.up else 0.0)
        yield switch_up

        uplink_up = GaugeMetricFamily(
            "its_uplink_up", "Backhaul uplink link state (1 up, 0 down).", labels=["uplink_id", "site"]
        )
        for uplink in snapshot.uplinks:
            uplink_up.add_metric([uplink.uplink_id, uplink.site], 1.0 if uplink.up else 0.0)
        yield uplink_up


def _only_sites(snapshot: FieldSnapshot, sites: set[str]) -> FieldSnapshot:
    return replace(
        snapshot,
        devices=tuple(item for item in snapshot.devices if item.site in sites),
        cabinets=tuple(item for item in snapshot.cabinets if item.site in sites),
        switches=tuple(item for item in snapshot.switches if item.site in sites),
        uplinks=tuple(item for item in snapshot.uplinks if item.site in sites),
    )


def build_registry(collector: FieldMetricsCollector) -> CollectorRegistry:
    registry = CollectorRegistry(auto_describe=False)
    registry.register(collector)
    return registry

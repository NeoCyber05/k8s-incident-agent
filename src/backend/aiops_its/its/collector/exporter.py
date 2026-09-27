"""Prometheus exposition of the latest ITS field snapshot.

Metric contract (see its-iot-integration-plan.md §4.2): units in names, a
bounded label set, and static metadata only on ``its_device_info`` so model or
geo attributes never multiply time-series cardinality.
"""

from __future__ import annotations

from collections.abc import Iterator
import threading

from prometheus_client import CollectorRegistry
from prometheus_client.core import GaugeMetricFamily, Metric

from aiops_its.its.readings import FieldSnapshot
from aiops_its.its.topology import Topology

_DEVICE_LABELS = ["device_id", "device_type", "site", "cabinet_id", "switch_id"]
_CAMERA_LABELS = ["device_id", "site", "cabinet_id"]
_CABINET_LABELS = ["cabinet_id", "site"]


class FieldMetricsCollector:
    def __init__(self, topology: Topology, source_name: str) -> None:
        self.topology = topology
        self.source_name = source_name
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

        info = GaugeMetricFamily(
            "its_device_info",
            "Static ITS device metadata from the topology (value is always 1).",
            labels=["device_id", "device_type", "model", "installed_at", "heading"],
        )
        for node in self.topology.devices():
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
        for device in snapshot.devices:
            up.add_metric(
                [device.device_id, device.device_type, device.site, device.cabinet_id, device.switch_id],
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
        yield from (up, poe, bitrate, baseline, fps, drop)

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
        for cabinet in snapshot.cabinets:
            labels = [cabinet.cabinet_id, cabinet.site]
            power.add_metric(labels, 1.0 if cabinet.power_supply_ok else 0.0)
            battery.add_metric(labels, cabinet.ups_battery_ratio)
            temperature.add_metric(labels, cabinet.temperature_celsius)
            fan.add_metric(labels, cabinet.fan_rpm)
        yield from (power, battery, temperature, fan)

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


def build_registry(collector: FieldMetricsCollector) -> CollectorRegistry:
    registry = CollectorRegistry(auto_describe=False)
    registry.register(collector)
    return registry

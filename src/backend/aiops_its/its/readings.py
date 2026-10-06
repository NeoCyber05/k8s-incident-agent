"""Collector-facing field telemetry snapshot.

This is the contract between any ``DeviceSource`` (simulator today; MQTT,
RTSP probe or SNMP adapters later) and the Prometheus exporter. Sources only
report what an external observer could measure: an unreachable device has no
bitrate or FPS, only ``up=False``.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True)
class DeviceReading:
    device_id: str
    device_type: str
    site: str
    cabinet_id: str
    switch_id: str
    port: str
    up: bool
    poe_watts: float = 0.0
    bitrate_kbps: float | None = None
    baseline_bitrate_kbps: float | None = None
    fps: float | None = None
    frame_drop_ratio: float | None = None
    # RTSP OPTIONS request/response latency (Task 5): optional, decoupled
    # from stream health -- None whenever no valid authenticated measurement
    # is available, never a stand-in zero. Backward compatible: absent in
    # any snapshot/reading dict produced before this field existed.
    rtsp_response_latency_seconds: float | None = None
    rtsp_latency_observed_at: float | None = None
    # Catalog metrics keyed by MetricSpec.key; only present while the device is reachable.
    metrics: dict[str, float] = field(default_factory=dict)
    # Real collectors only: does the host still answer at all (TCP refused, RTSP error or MQTT
    # online) even though its service is down? Separates a hung firmware (power cycle helps)
    # from a dead/unplugged host (field work). None when the source cannot tell.
    host_reachable: bool | None = None


@dataclass(frozen=True)
class CabinetReading:
    cabinet_id: str
    site: str
    power_supply_ok: bool
    ups_battery_ratio: float
    temperature_celsius: float
    fan_rpm: float
    # False when the cabinet monitor stopped reporting (MQTT LWT / stale telemetry):
    # the other fields are then the last known values and are not exported.
    reachable: bool = True


@dataclass(frozen=True)
class SwitchReading:
    switch_id: str
    site: str
    cabinet_id: str
    up: bool


@dataclass(frozen=True)
class UplinkReading:
    uplink_id: str
    site: str
    up: bool


@dataclass(frozen=True)
class FieldSnapshot:
    taken_at: float
    devices: tuple[DeviceReading, ...] = ()
    cabinets: tuple[CabinetReading, ...] = ()
    switches: tuple[SwitchReading, ...] = ()
    uplinks: tuple[UplinkReading, ...] = ()
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "FieldSnapshot":
        return cls(
            taken_at=float(data["taken_at"]),
            devices=tuple(DeviceReading(**item) for item in data.get("devices", [])),
            cabinets=tuple(CabinetReading(**item) for item in data.get("cabinets", [])),
            switches=tuple(SwitchReading(**item) for item in data.get("switches", [])),
            uplinks=tuple(UplinkReading(**item) for item in data.get("uplinks", [])),
            metadata=dict(data.get("metadata") or {}),
        )

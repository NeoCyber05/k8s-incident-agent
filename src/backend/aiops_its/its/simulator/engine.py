"""Deterministic ITS field-device simulator (test double for real devices).

Ground truth lives here; observable state is *derived* from the topology, so
a cabinet power loss propagates to its switch and every device behind it
without any scenario listing those devices explicitly.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
import math
import random
import time
from typing import Any, Literal

from aiops_its.its.readings import (
    CabinetReading,
    DeviceReading,
    FieldSnapshot,
    SwitchReading,
    UplinkReading,
)
from aiops_its.its.topology import Topology

DeviceFault = Literal["none", "poe_hang", "hardware"]

AMBIENT_CELSIUS = 34.0
FAN_COOLING_CELSIUS = 0.0
FAN_FAILED_HEATING_CELSIUS = 36.0
THERMAL_TIME_CONSTANT_S = 120.0
NOMINAL_FAN_RPM = 2400.0
CAMERA_FPS = 25.0
DEFAULT_BITRATE_KBPS = 4096.0
SENSOR_POE_WATTS = 3.5
# RTSP OPTIONS latency distribution (Task 5 seam for Task 12's benchmark):
# a healthy camera's per-device baseline is drawn once at init from this
# range; a faulted camera multiplies that baseline, well above normal noise.
LATENCY_BASELINE_RANGE_S = (0.03, 0.07)
LATENCY_FAULT_MULTIPLIER = 6.0


class SimulatorError(ValueError):
    """Raised for invalid fault injection or device actions."""


@dataclass
class CabinetTruth:
    grid_ok: bool = True
    ups_capacity_s: float = 1200.0
    ups_remaining_s: float = 1200.0
    temperature: float = AMBIENT_CELSIUS
    fan_ok: bool = True
    thermal_ramp: dict[str, float] | None = None


@dataclass
class DeviceTruth:
    fault: DeviceFault = "none"
    lens_factor: float = 1.0
    lens_drop_per_minute: float = 0.0
    flap_period_s: float = 0.0
    frame_drop_base: float = 0.002
    metric_faults: set[str] = field(default_factory=set)
    metric_profiles: dict[str, dict[str, Any]] = field(default_factory=dict)
    # Seeded per-camera RTSP OPTIONS latency baseline (Task 5); unused for
    # non-camera devices. ``latency_faulted`` is a single-camera fault-
    # injection mode for Task 12's benchmark (peer_mad needs one obviously
    # slow device among otherwise-comparable peers).
    latency_base_seconds: float = 0.045
    latency_faulted: bool = False
    rebooting_until: float = 0.0


@dataclass
class SimulatorState:
    cabinets: dict[str, CabinetTruth] = field(default_factory=dict)
    devices: dict[str, DeviceTruth] = field(default_factory=dict)
    uplinks_ok: dict[str, bool] = field(default_factory=dict)
    switches_ok: dict[str, bool] = field(default_factory=dict)
    collector_stalled: bool = False
    uplink_override: dict[str, str] = field(default_factory=dict)


class FieldSimulator:
    def __init__(self, topology: Topology, *, seed: int = 7, time_scale: float = 1.0) -> None:
        if time_scale <= 0:
            raise SimulatorError("time_scale must be positive")
        # Sites marked telemetry_source: real belong to the field gateway; the simulator never models them.
        self.topology = topology.restricted_to_source("simulator")
        self.seed = seed
        self.time_scale = time_scale
        self.sim_seconds = 0.0
        self._rng = random.Random(seed)
        self.state = self._initial_state()

    def _initial_state(self) -> SimulatorState:
        state = SimulatorState()
        for cabinet in self.topology.nodes("cabinet"):
            capacity = float(cabinet.attributes.get("ups_capacity_min", 20)) * 60.0
            state.cabinets[cabinet.id] = CabinetTruth(ups_capacity_s=capacity, ups_remaining_s=capacity)
        for device in self.topology.devices():
            state.devices[device.id] = DeviceTruth(latency_base_seconds=self._rng.uniform(*LATENCY_BASELINE_RANGE_S))
        for uplink in self.topology.nodes("uplink"):
            state.uplinks_ok[uplink.id] = True
        for switch in self.topology.nodes("switch"):
            state.switches_ok[switch.id] = True
        return state

    def reseed(self, seed: int) -> None:
        self.seed = seed
        self._rng = random.Random(seed)

    def set_topology(self, topology: Topology) -> None:
        """Adopt an edited inventory: surviving nodes keep their truth, new nodes start healthy."""
        old = self.state
        self.topology = topology.restricted_to_source("simulator")
        fresh = self._initial_state()
        fresh.cabinets.update({key: value for key, value in old.cabinets.items() if key in fresh.cabinets})
        fresh.devices.update({key: value for key, value in old.devices.items() if key in fresh.devices})
        fresh.uplinks_ok.update({key: value for key, value in old.uplinks_ok.items() if key in fresh.uplinks_ok})
        fresh.switches_ok.update({key: value for key, value in old.switches_ok.items() if key in fresh.switches_ok})
        fresh.uplink_override = {
            key: value for key, value in old.uplink_override.items()
            if key in fresh.switches_ok and value in fresh.uplinks_ok
        }
        fresh.collector_stalled = old.collector_stalled
        self.state = fresh

    # -- time -------------------------------------------------------------

    def advance(self, real_seconds: float) -> None:
        dt = max(0.0, real_seconds) * self.time_scale
        if dt == 0:
            return
        self.sim_seconds += dt
        for cabinet in self.state.cabinets.values():
            if cabinet.grid_ok:
                cabinet.ups_remaining_s = min(cabinet.ups_capacity_s, cabinet.ups_remaining_s + dt * 0.2)
            else:
                cabinet.ups_remaining_s = max(0.0, cabinet.ups_remaining_s - dt)
            powered = cabinet.grid_ok or cabinet.ups_remaining_s > 0
            if cabinet.thermal_ramp is not None:
                rate_per_sec = cabinet.thermal_ramp["rate_c_per_minute"] / 60.0
                ceiling = cabinet.thermal_ramp["ceiling_c"]
                cabinet.temperature = min(ceiling, cabinet.temperature + rate_per_sec * dt)
            else:
                target = AMBIENT_CELSIUS + (
                    FAN_COOLING_CELSIUS if cabinet.fan_ok or not powered else FAN_FAILED_HEATING_CELSIUS
                )
                alpha = 1.0 - math.exp(-dt / THERMAL_TIME_CONSTANT_S)
                cabinet.temperature += (target - cabinet.temperature) * alpha
        for device in self.state.devices.values():
            if device.lens_drop_per_minute > 0:
                device.lens_factor = max(0.05, device.lens_factor - device.lens_drop_per_minute * dt / 60.0)

    # -- derived observable state ----------------------------------------

    def cabinet_powered(self, cabinet_id: str) -> bool:
        cabinet = self.state.cabinets[cabinet_id]
        return cabinet.grid_ok or cabinet.ups_remaining_s > 0

    def switch_up(self, switch_id: str) -> bool:
        node = self.topology.node(switch_id)
        cabinet_id = self.topology.cabinet_of(switch_id)
        override = self.state.uplink_override.get(switch_id)
        uplinks = [override] if override else [
            parent for parent in node.parents if self.topology.node(parent).kind == "uplink"
        ]
        return (
            self.state.switches_ok[switch_id]
            and cabinet_id is not None
            and self.cabinet_powered(cabinet_id)
            and all(self.state.uplinks_ok[uplink] for uplink in uplinks)
        )

    def device_up(self, device_id: str, switch_status: Mapping[str, bool] | None = None) -> bool:
        """``switch_status`` lets one observation reuse each switch's derived state."""
        node = self.topology.node(device_id)
        truth = self.state.devices[device_id]
        if self.sim_seconds < truth.rebooting_until:
            return False
        switch_id = node.parents[0]
        switch_ok = switch_status[switch_id] if switch_status is not None else self.switch_up(switch_id)
        if truth.fault != "none" or not switch_ok:
            return False
        if truth.flap_period_s > 0:
            return int(self.sim_seconds // truth.flap_period_s) % 2 == 0
        return True

    def snapshot(self, now: float | None = None) -> FieldSnapshot:
        taken_at = time.time() if now is None else now
        devices: list[DeviceReading] = []
        # Switch state cannot change within one observation: derive it once per switch.
        switch_status = {node.id: self.switch_up(node.id) for node in self.topology.nodes("switch")}
        for node in self.topology.devices():
            truth = self.state.devices[node.id]
            switch_id = node.parents[0]
            cabinet_id = self.topology.cabinet_of(node.id) or ""
            up = self.device_up(node.id, switch_status)
            powered_port = self.cabinet_powered(cabinet_id) and self.state.switches_ok[switch_id]
            spec = node.type_spec
            base_watts = spec.poe_watts if spec is not None else SENSOR_POE_WATTS
            poe_watts = 0.0
            if powered_port and truth.fault != "poe_hang":
                poe_watts = round(base_watts * (1 + self._rng.gauss(0, 0.02)), 2)
            reading: dict[str, Any] = {
                "device_id": node.id,
                "device_type": node.device_type or "unknown",
                "site": node.site_id,
                "cabinet_id": cabinet_id,
                "switch_id": switch_id,
                "port": str(node.attributes.get("switch_port", "")),
                "up": up,
                "poe_watts": poe_watts,
                "host_reachable": (
                    switch_status[switch_id] and truth.fault != "hardware"
                    and self.sim_seconds >= truth.rebooting_until
                ),
            }
            if node.family == "ip_camera":
                baseline = float(node.attributes.get("baseline_bitrate_kbps", DEFAULT_BITRATE_KBPS))
                reading["baseline_bitrate_kbps"] = baseline
                if up:
                    noise = 1 + self._rng.gauss(0, 0.03)
                    reading["bitrate_kbps"] = round(max(0.0, baseline * truth.lens_factor * noise), 1)
                    drop = truth.frame_drop_base + (1 - truth.lens_factor) * 0.05
                    drop = min(1.0, max(0.0, drop + self._rng.gauss(0, 0.001)))
                    reading["frame_drop_ratio"] = round(drop, 4)
                    reading["fps"] = round(CAMERA_FPS * (1 - drop), 2)
                    latency_mean = truth.latency_base_seconds * (
                        LATENCY_FAULT_MULTIPLIER if truth.latency_faulted else 1.0
                    )
                    latency = max(0.0, latency_mean + self._rng.gauss(0, latency_mean * 0.1))
                    reading["rtsp_response_latency_seconds"] = round(latency, 4)
                    reading["rtsp_latency_observed_at"] = round(taken_at, 3)
            if up and spec is not None:
                metrics: dict[str, float] = {}
                for metric in spec.metrics:
                    bounds = metric.sim_fault if metric.key in truth.metric_faults else metric.sim_normal
                    if bounds is not None:
                        metrics[metric.key] = round(self._rng.uniform(*bounds), 2)
                for key, profile in truth.metric_profiles.items():
                    elapsed = max(0.0, self.sim_seconds - profile["started_at"])
                    mode = profile["mode"]
                    base = profile["base"]
                    if mode == "missing":
                        metrics.pop(key, None)  # No synthetic zero during a telemetry gap.
                    elif mode == "stuck":
                        metrics[key] = base
                    elif mode == "drift":
                        delta = profile["rate_per_second"] * elapsed
                        metrics[key] = round(base + delta, 3)
                        if spec.metric("reference_error_pct"):
                            metrics["reference_error_pct"] = round(abs(delta) / max(abs(base), 1) * 100, 3)
                    elif mode == "ramp":
                        # A monotonic real-world change (e.g. a rising water level): unlike
                        # "drift", this never synthesizes reference_error_pct -- a ramp models
                        # the environment actually changing, not this sensor disagreeing with
                        # an independent reference, so it must never read as a device fault.
                        metrics[key] = round(base + profile["rate_per_second"] * elapsed, 3)
                    elif mode == "seasonal":
                        low, high = profile["normal"]
                        metrics[key] = round((low + high) / 2 + (high - low) / 2 * math.sin(2 * math.pi * elapsed / profile["period_seconds"]), 3)
                    elif mode == "noisy":
                        metrics[key] = round(base + profile["amplitude"] * math.sin(
                            2 * math.pi * elapsed / profile["period_seconds"]
                        ) + self._rng.gauss(0, profile["noise_std"]), 3)
                    if mode in ("missing", "stuck") and spec.metric("data_age_seconds"):
                        metrics["data_age_seconds"] = max(metrics.get("data_age_seconds", 0), elapsed)
                if node.device_type == "water_flow":
                    area = float(node.attributes.get("cross_section_area_m2", 2.5))
                    # Q = v*A. A is commissioned at the measurement section, not universal.
                    if "flow_m3s" in metrics and "velocity_mps" in metrics and (
                        "flow_m3s" in truth.metric_faults or "flow_m3s" in truth.metric_profiles
                    ):
                        metrics["velocity_mps"] = round(metrics["flow_m3s"] / area, 3)
                    elif "velocity_mps" in metrics and "flow_m3s" in metrics:
                        metrics["flow_m3s"] = round(metrics["velocity_mps"] * area, 3)
                if metrics:
                    reading["metrics"] = metrics
            devices.append(DeviceReading(**reading))

        cabinets = []
        for node in self.topology.nodes("cabinet"):
            truth = self.state.cabinets[node.id]
            powered = self.cabinet_powered(node.id)
            fan_rpm = 0.0
            if powered and truth.fan_ok:
                fan_rpm = round(NOMINAL_FAN_RPM * (1 + self._rng.gauss(0, 0.02)), 0)
            cabinets.append(
                CabinetReading(
                    cabinet_id=node.id,
                    site=node.site_id,
                    power_supply_ok=truth.grid_ok,
                    ups_battery_ratio=round(truth.ups_remaining_s / truth.ups_capacity_s, 4),
                    temperature_celsius=round(truth.temperature + self._rng.gauss(0, 0.2), 2),
                    fan_rpm=fan_rpm,
                )
            )

        switches = [
            SwitchReading(
                switch_id=node.id,
                site=node.site_id,
                cabinet_id=self.topology.cabinet_of(node.id) or "",
                up=switch_status[node.id],
            )
            for node in self.topology.nodes("switch")
        ]
        uplinks = [
            UplinkReading(uplink_id=node.id, site=node.site_id, up=self.state.uplinks_ok[node.id])
            for node in self.topology.nodes("uplink")
        ]
        return FieldSnapshot(
            taken_at=taken_at,
            devices=tuple(devices),
            cabinets=tuple(cabinets),
            switches=tuple(switches),
            uplinks=tuple(uplinks),
            metadata={"sim_seconds": round(self.sim_seconds, 3), "seed": self.seed},
        )

    # -- fault injection --------------------------------------------------

    def _require(self, node_id: str, kind: str):
        node = self.topology.get(node_id)
        if node is None or node.kind != kind:
            raise SimulatorError(f"{node_id!r} is not a known {kind}")
        return node

    def grid_off(self, cabinet_id: str, ups_remaining_ratio: float | None = None) -> None:
        self._require(cabinet_id, "cabinet")
        cabinet = self.state.cabinets[cabinet_id]
        cabinet.grid_ok = False
        if ups_remaining_ratio is not None:
            ratio = min(1.0, max(0.0, float(ups_remaining_ratio)))
            cabinet.ups_remaining_s = cabinet.ups_capacity_s * ratio

    def grid_on(self, cabinet_id: str) -> None:
        self._require(cabinet_id, "cabinet")
        self.state.cabinets[cabinet_id].grid_ok = True

    def fan_fail(self, cabinet_id: str) -> None:
        self._require(cabinet_id, "cabinet")
        self.state.cabinets[cabinet_id].fan_ok = False

    def thermal_ramp(
        self, cabinet_id: str, rate_c_per_minute: float = 2.0, ceiling_c: float = 70.0
    ) -> None:
        self._require(cabinet_id, "cabinet")
        rate = float(rate_c_per_minute)
        ceiling = float(ceiling_c)
        if not math.isfinite(rate) or rate <= 0:
            raise SimulatorError("rate_c_per_minute must be finite and positive")
        cabinet = self.state.cabinets[cabinet_id]
        if not math.isfinite(ceiling) or ceiling <= cabinet.temperature:
            raise SimulatorError("ceiling_c must be finite and strictly greater than current temperature")
        cabinet.thermal_ramp = {
            "rate_c_per_minute": rate,
            "ceiling_c": ceiling,
        }

    def uplink_down(self, uplink_id: str) -> None:
        self._require(uplink_id, "uplink")
        self.state.uplinks_ok[uplink_id] = False

    def switch_fail(self, switch_id: str) -> None:
        self._require(switch_id, "switch")
        self.state.switches_ok[switch_id] = False

    def switch_uplink_failover(self, site_id: str) -> dict[str, Any]:
        """Move switches affected by an uplink outage to a healthy same-site backup."""
        self._require(site_id, "site")
        spares = [
            uplink.id for uplink in self.topology.nodes("uplink")
            if uplink.site_id == site_id and self.state.uplinks_ok[uplink.id]
        ]
        moved: dict[str, str] = {}
        for switch in self.topology.nodes("switch"):
            if switch.site_id != site_id or switch.id in self.state.uplink_override:
                continue
            primary = [parent for parent in switch.parents if self.topology.node(parent).kind == "uplink"]
            if not primary or all(self.state.uplinks_ok[parent] for parent in primary):
                continue
            spare = next((uplink for uplink in spares if uplink not in primary), None)
            if spare is None:
                raise SimulatorError(f"{site_id} has no healthy backup uplink")
            moved[switch.id] = spare
        self.state.uplink_override.update(moved)
        return {"site_id": site_id, "action": "switch_uplink_failover", "moved": moved, "recovered": bool(moved)}

    def device_fail(self, device_id: str, mode: DeviceFault = "poe_hang") -> None:
        self._require(device_id, "device")
        if mode not in ("poe_hang", "hardware"):
            raise SimulatorError(f"unsupported device fault {mode!r}")
        self.state.devices[device_id].fault = mode

    def lens_degrade(self, device_id: str, drop_per_minute: float = 0.01) -> None:
        node = self._require(device_id, "device")
        if node.family != "ip_camera":
            raise SimulatorError(f"{device_id} is not a camera")
        self.state.devices[device_id].lens_drop_per_minute = max(0.0, float(drop_per_minute))

    def flap(self, device_id: str, period_s: float = 10.0) -> None:
        self._require(device_id, "device")
        self.state.devices[device_id].flap_period_s = max(1.0, float(period_s))

    def latency_fault(self, device_id: str, enabled: bool = True) -> None:
        """Single-camera RTSP-latency fault injection (Task 12 benchmark seam).

        Multiplies the device's own seeded latency baseline well above
        normal noise, leaving every other camera's latency -- and this
        device's up/bitrate/fps/frame_drop_ratio -- untouched, so a
        peer_mad outlier monitor sees exactly one obviously slow peer
        among otherwise-comparable ones.
        """

        node = self._require(device_id, "device")
        if node.family != "ip_camera":
            raise SimulatorError(f"{device_id} is not a camera")
        self.state.devices[device_id].latency_faulted = bool(enabled)

    def metric_fault(self, device_id: str, metric: str, mode: str = "fault") -> None:
        """Push one catalog metric into (or back out of) its simulated fault range."""
        node = self._require(device_id, "device")
        spec = node.type_spec.metric(metric) if node.type_spec is not None else None
        if spec is None or spec.sim_fault is None:
            raise SimulatorError(f"{device_id} has no simulated metric {metric!r} with a fault range")
        faults = self.state.devices[device_id].metric_faults
        if mode == "fault":
            faults.add(metric)
        elif mode == "clear":
            faults.discard(metric)
        else:
            raise SimulatorError(f"unsupported metric fault mode {mode!r}")

    def collector_stall(self, stalled: bool = True) -> None:
        self.state.collector_stalled = bool(stalled)

    def metric_profile(
        self, device_id: str, metric: str, mode: str = "missing", *,
        rate_per_second: float = 0.001, period_seconds: float = 600.0,
        base_value: float | None = None, amplitude: float = 0.0, noise_std: float = 0.0,
    ) -> None:
        """Time-dependent observations, with separate measurement age and reference error.

        A stuck measurement here represents a held last sample with an unchanged
        measurement timestamp, not every possible sensor failure. Silent firmware
        that refreshes timestamps requires independent reference telemetry.

        ``drift`` and ``ramp`` both move the metric linearly over time but mean
        different things: ``drift`` models this sensor disagreeing with an
        independent reference (synthesizes ``reference_error_pct``, a
        device_health symptom), while ``ramp`` models the real-world quantity
        itself changing (e.g. a rising water level) and never touches
        ``reference_error_pct`` -- callers modelling an ``environment``-meaning
        hazard must use ``ramp``, not ``drift``.
        """
        node = self._require(device_id, "device")
        spec = node.type_spec.metric(metric) if node.type_spec else None
        if spec is None or spec.sim_normal is None:
            raise SimulatorError(f"{device_id} has no simulated metric {metric!r}")
        if mode not in ("missing", "stuck", "drift", "ramp", "seasonal", "noisy", "clear"):
            raise SimulatorError(f"unsupported metric profile {mode!r}")
        if not math.isfinite(rate_per_second) or not math.isfinite(period_seconds) or period_seconds <= 0:
            raise SimulatorError("metric profile parameters must be finite; period must be positive")
        if any(not math.isfinite(v) or v < 0 for v in (amplitude, noise_std)) or (base_value is not None and not math.isfinite(base_value)):
            raise SimulatorError("base must be finite; amplitude and noise must be finite and nonnegative")
        profiles = self.state.devices[device_id].metric_profiles
        if mode == "clear":
            profiles.pop(metric, None)
            return
        profiles[metric] = {
            "mode": mode, "started_at": self.sim_seconds,
            "base": sum(spec.sim_normal) / 2 if base_value is None else base_value, "normal": spec.sim_normal,
            "rate_per_second": rate_per_second, "period_seconds": period_seconds,
            "amplitude": amplitude, "noise_std": noise_std,
        }

    def recover(self) -> None:
        """Clear every injected fault; physical state (heat, battery) relaxes over time."""
        for cabinet in self.state.cabinets.values():
            cabinet.grid_ok = True
            cabinet.fan_ok = True
            cabinet.thermal_ramp = None
        for device in self.state.devices.values():
            device.fault = "none"
            device.lens_factor = 1.0
            device.lens_drop_per_minute = 0.0
            device.flap_period_s = 0.0
            device.metric_faults.clear()
            device.metric_profiles.clear()
            device.latency_faulted = False
        for key in self.state.uplinks_ok:
            self.state.uplinks_ok[key] = True
        for key in self.state.switches_ok:
            self.state.switches_ok[key] = True
        self.state.uplink_override.clear()
        self.state.collector_stalled = False

    # -- remediation actions (targets of the Action Control Plane) --------

    @staticmethod
    def _restart_downtime(downtime_s: float) -> float:
        try:
            duration = float(downtime_s)
        except (TypeError, ValueError, OverflowError) as exc:
            raise SimulatorError("downtime_s must be finite") from exc
        if not math.isfinite(duration):
            raise SimulatorError("downtime_s must be finite")
        return max(0.0, duration)

    def reset_poe_port(self, device_id: str, downtime_s: float = 0.0) -> dict[str, Any]:
        node = self._require(device_id, "device")
        if node.type_spec and (node.type_spec.poe_watts <= 0 or "reset_poe_port" not in node.type_spec.allowed_actions):
            raise SimulatorError(f"PoE reset is not allowed for {device_id}")
        duration = self._restart_downtime(downtime_s)
        truth = self.state.devices[device_id]
        recovered = truth.fault == "poe_hang"
        if recovered:
            truth.fault = "none"
        truth.rebooting_until = self.sim_seconds + duration
        return {"device_id": device_id, "action": "reset_poe_port", "recovered": recovered, "up": self.device_up(device_id)}

    def reboot_device(self, device_id: str, downtime_s: float = 0.0) -> dict[str, Any]:
        node = self._require(device_id, "device")
        if node.type_spec and "reboot_device" not in node.type_spec.allowed_actions:
            raise SimulatorError(f"Reboot is not allowed for {device_id}")
        duration = self._restart_downtime(downtime_s)
        truth = self.state.devices[device_id]
        recovered = truth.fault == "poe_hang" or truth.flap_period_s > 0
        truth.flap_period_s = 0.0
        if truth.fault == "poe_hang":
            truth.fault = "none"
        truth.rebooting_until = self.sim_seconds + duration
        return {"device_id": device_id, "action": "reboot_device", "recovered": recovered, "up": self.device_up(device_id)}

    def fault_summary(self) -> dict[str, Any]:
        return {
            "cabinets": {
                key: {
                    "grid_ok": value.grid_ok,
                    "fan_ok": value.fan_ok,
                    "ups_remaining_s": round(value.ups_remaining_s, 1),
                    "temperature": round(value.temperature, 2),
                }
                for key, value in self.state.cabinets.items()
            },
            "devices": {
                key: {
                    "fault": value.fault,
                    "lens_factor": round(value.lens_factor, 4),
                    "flap_period_s": value.flap_period_s,
                    "metric_faults": sorted(value.metric_faults),
                    "latency_faulted": value.latency_faulted,
                }
                for key, value in self.state.devices.items()
                if (
                    value.fault != "none" or value.lens_factor < 1 or value.flap_period_s
                    or value.metric_faults or value.latency_faulted
                )
            },
            "uplinks_ok": dict(self.state.uplinks_ok),
            "switches_ok": dict(self.state.switches_ok),
            "collector_stalled": self.state.collector_stalled,
        }

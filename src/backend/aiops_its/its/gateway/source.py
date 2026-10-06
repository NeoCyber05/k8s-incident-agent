"""``DeviceSource`` for physical devices on ``telemetry_source: real`` sites.

Mapping (plan_its_iot_production_integration.md §4.3):

* cabinet  – MQTT telemetry of the cabinet monitor (``mqtt_node``, default the
  cabinet id); ``reachable=False`` on LWT ``offline`` or stale telemetry.
* camera   – RTSP probe of ``rtsp_host:rtsp_port/rtsp_path`` (credential from
  the env var named by ``rtsp_credential_env``); MQTT ``stream_ok``/``rssi``
  of its ``mqtt_node`` ride along as event details.
* other    – MQTT telemetry freshness of ``mqtt_node``; catalog metrics are
  read from the telemetry keys. ``probe_host``/``probe_port`` gives a TCP probe.
* switch / uplink – TCP connect to ``probe_host:probe_port``; nodes without a
  probe target are not reported (unknown is not "down").

Each probe is isolated: one camera timing out marks that camera down and never
drops the snapshot.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
import os
import time
from typing import Any, Callable

from aiops_its.its.gateway.mqtt_bridge import MqttBridge, NodeState
from aiops_its.its.gateway.rtsp_probe import ProbeResult, RtspProber, tcp_probe
from aiops_its.its.readings import (
    CabinetReading,
    DeviceReading,
    FieldSnapshot,
    SwitchReading,
    UplinkReading,
)
from aiops_its.its.topology import Topology, TopologyNode
from aiops_its.platform_kernel.observability import get_logger

logger = get_logger("aiops_its.its.gateway.source")

REAL_SOURCE = "real"
MAINS_OK_VOLTS = 10.5
# Probe outcomes that prove the host itself still answers (only its service is broken).
HOST_ALIVE_STAGES = frozenset({"tcp_refused", "rtsp_error", "no_frames"})


def _float(value: Any) -> float | None:
    try:
        return None if value is None or isinstance(value, bool) else float(value)
    except (TypeError, ValueError):
        return None


class RealDeviceSource:
    name = "real"

    def __init__(
        self,
        topology: Topology,
        bridge: MqttBridge,
        prober: RtspProber,
        *,
        tcp: Callable[..., Any] = tcp_probe,
        env: Mapping[str, str] | None = None,
        clock: Callable[[], float] = time.time,
        cabinet_stale_seconds: float = 10.0,
        device_stale_seconds: float = 5.0,
        tcp_timeout_seconds: float = 1.0,
    ) -> None:
        self.bridge = bridge
        self.prober = prober
        self.tcp = tcp
        self.env = env if env is not None else os.environ
        self.clock = clock
        self.cabinet_stale_seconds = cabinet_stale_seconds
        self.device_stale_seconds = device_stale_seconds
        self.tcp_timeout_seconds = tcp_timeout_seconds
        self.topology = topology

    @property
    def topology(self) -> Topology:
        return self._topology

    @topology.setter
    def topology(self, topology: Topology) -> None:
        self._topology = topology.restricted_to_source(REAL_SOURCE)

    async def poll(self) -> FieldSnapshot | None:
        topology = self.topology
        now = self.clock()
        cabinets = {node.id: self._cabinet(node, now) for node in topology.nodes("cabinet")}

        devices = topology.devices()
        device_results = await asyncio.gather(
            *(self._guard(self._device(node, cabinets, now), node.id) for node in devices)
        )
        switch_nodes = [node for node in topology.nodes("switch") if node.attributes.get("probe_host")]
        uplink_nodes = [node for node in topology.nodes("uplink") if node.attributes.get("probe_host")]
        link_states = await asyncio.gather(
            *(self._tcp_up(node) for node in [*switch_nodes, *uplink_nodes])
        )
        switch_up = dict(zip((node.id for node in switch_nodes), link_states[: len(switch_nodes)]))
        uplink_up = dict(zip((node.id for node in uplink_nodes), link_states[len(switch_nodes):]))

        readings = [reading for reading, _ in device_results]
        details = {node.id: detail for node, (_, detail) in zip(devices, device_results)}
        return FieldSnapshot(
            taken_at=now,
            devices=tuple(readings),
            cabinets=tuple(cabinets.values()),
            switches=tuple(
                SwitchReading(
                    switch_id=node.id,
                    site=node.site_id,
                    cabinet_id=topology.cabinet_of(node.id) or "",
                    up=switch_up[node.id],
                )
                for node in switch_nodes
            ),
            uplinks=tuple(
                UplinkReading(uplink_id=node.id, site=node.site_id, up=uplink_up[node.id]) for node in uplink_nodes
            ),
            metadata={"source": self.name, "device_details": details},
        )

    # -- cabinets ------------------------------------------------------------

    def _cabinet(self, node: TopologyNode, now: float) -> CabinetReading:
        state = self.bridge.node(str(node.attributes.get("mqtt_node") or node.id))
        telemetry = state.telemetry if state is not None else {}
        reachable = state is not None and state.fresh(now, self.cabinet_stale_seconds)
        power_ok = telemetry.get("power_supply_ok")
        if not isinstance(power_ok, bool):
            mains = _float(telemetry.get("mains_v"))
            power_ok = mains is not None and mains > MAINS_OK_VOLTS
        return CabinetReading(
            cabinet_id=node.id,
            site=node.site_id,
            power_supply_ok=bool(power_ok),
            ups_battery_ratio=min(1.0, max(0.0, _float(telemetry.get("ups_battery_ratio")) or 0.0)),
            temperature_celsius=_float(telemetry.get("temperature_c")) or 0.0,
            fan_rpm=_float(telemetry.get("fan_rpm")) or 0.0,
            reachable=reachable,
        )

    # -- devices -------------------------------------------------------------

    async def _guard(self, coroutine, device_id: str) -> tuple[DeviceReading, dict[str, Any]]:
        try:
            return await coroutine
        except Exception as exc:  # a broken probe must not drop the snapshot
            logger.warning(f"Probe of {device_id} failed: {exc}")
            node = self.topology.node(device_id)
            return self._reading(node, up=False), {"probe_stage": "probe_error"}

    def _reading(self, node: TopologyNode, *, up: bool, poe_watts: float = 0.0, **fields: Any) -> DeviceReading:
        return DeviceReading(
            device_id=node.id,
            device_type=node.device_type or "unknown",
            site=node.site_id,
            cabinet_id=self.topology.cabinet_of(node.id) or "",
            switch_id=node.parents[0],
            port=str(node.attributes.get("switch_port", "")),
            up=up,
            poe_watts=poe_watts,
            **fields,
        )

    async def _device(
        self, node: TopologyNode, cabinets: Mapping[str, CabinetReading], now: float
    ) -> tuple[DeviceReading, dict[str, Any]]:
        attributes = node.attributes
        mqtt_state = self.bridge.node(str(attributes["mqtt_node"])) if attributes.get("mqtt_node") else None
        detail: dict[str, Any] = {}
        if mqtt_state is not None:
            detail["mqtt_status"] = mqtt_state.status or "unknown"
            for key in ("stream_ok", "rssi"):
                if key in mqtt_state.telemetry:
                    detail[key] = mqtt_state.telemetry[key]

        fields: dict[str, Any] = {}
        if node.device_type == "camera":
            baseline = _float(attributes.get("baseline_bitrate_kbps"))
            if baseline is not None:
                fields["baseline_bitrate_kbps"] = baseline
        if attributes.get("rtsp_host"):
            result = await self._probe_rtsp(node)
            up = result.up
            detail["probe_stage"] = result.stage
            if result.up:
                fields.update(bitrate_kbps=result.bitrate_kbps, fps=result.fps, frame_drop_ratio=result.frame_drop_ratio)
            # Latency is a decoupled diagnostic: it rides along regardless of
            # whether the ffprobe-measured stream itself is healthy, and a
            # missing measurement never affects `up`/`probe_stage` above.
            if result.rtsp_response_latency_seconds is not None:
                fields["rtsp_response_latency_seconds"] = result.rtsp_response_latency_seconds
                fields["rtsp_latency_observed_at"] = result.rtsp_latency_observed_at
        elif attributes.get("probe_host"):
            stage = await self.tcp(
                str(attributes["probe_host"]), int(attributes.get("probe_port") or 80),
                timeout_seconds=self.tcp_timeout_seconds,
            )
            up = stage == "ok"
            detail["probe_stage"] = stage
        elif mqtt_state is not None:
            up = mqtt_state.fresh(now, self.device_stale_seconds)
            detail["probe_stage"] = "ok" if up else "mqtt_stale"
        else:
            up = False
            detail["probe_stage"] = "unmonitored" if not attributes.get("mqtt_node") else "mqtt_stale"

        if up and mqtt_state is not None and node.type_spec is not None:
            metrics = {
                metric.key: value
                for metric in node.type_spec.metrics
                if (value := _float(mqtt_state.telemetry.get(metric.key))) is not None
            }
            if metrics:
                fields["metrics"] = metrics
        poe = self._poe_watts(node, cabinets.get(self.topology.cabinet_of(node.id) or ""), up)
        fields["host_reachable"] = up or detail["probe_stage"] in HOST_ALIVE_STAGES or (
            mqtt_state is not None and mqtt_state.fresh(now, self.device_stale_seconds)
        )
        return self._reading(node, up=up, poe_watts=poe, **fields), detail

    async def _probe_rtsp(self, node: TopologyNode) -> ProbeResult:
        attributes = node.attributes
        credential_env = attributes.get("rtsp_credential_env")
        credential = self.env.get(str(credential_env)) if credential_env else None
        return await self.prober.probe(
            str(attributes["rtsp_host"]),
            int(attributes.get("rtsp_port") or 554),
            str(attributes.get("rtsp_path") or "/"),
            credential,
        )

    def _poe_watts(self, node: TopologyNode, cabinet: CabinetReading | None, up: bool) -> float:
        """Port power from the relay that stands in for a PoE port."""
        watts = node.type_spec.poe_watts if node.type_spec is not None else 0.0
        if cabinet is None or not cabinet.reachable:
            return watts if up else 0.0
        if not cabinet.power_supply_ok:
            return 0.0
        relay = node.attributes.get("power_relay")
        if relay is not None:
            state = self._cabinet_state(node)
            relays = state.telemetry.get("relays") if state is not None else None
            if isinstance(relays, Mapping) and str(relays.get(str(relay), "closed")).lower() == "open":
                return 0.0
        return watts

    def _cabinet_state(self, node: TopologyNode) -> NodeState | None:
        cabinet_id = self.topology.cabinet_of(node.id)
        if cabinet_id is None:
            return None
        cabinet = self.topology.node(cabinet_id)
        return self.bridge.node(str(cabinet.attributes.get("mqtt_node") or cabinet.id))

    async def _tcp_up(self, node: TopologyNode) -> bool:
        try:
            stage = await self.tcp(
                str(node.attributes["probe_host"]), int(node.attributes.get("probe_port") or 80),
                timeout_seconds=self.tcp_timeout_seconds,
            )
        except Exception:
            return False
        return stage == "ok"

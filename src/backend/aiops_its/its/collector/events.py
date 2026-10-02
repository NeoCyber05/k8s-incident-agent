"""Derive structured JSON device events from consecutive snapshots.

Events go to stdout; Alloy ships them to Loki with the ``its_device_json``
log profile so RCA evidence collection can cite state transitions.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
from typing import Any, Callable

from aiops_its.its.readings import FieldSnapshot

TEMPERATURE_THRESHOLDS = (55.0, 65.0)
UPS_LOW_RATIO = 0.2


def _event(
    snapshot: FieldSnapshot,
    *,
    level: str,
    event: str,
    message: str,
    site: str,
    cabinet_id: str | None = None,
    device_id: str | None = None,
    **fields: Any,
) -> dict[str, Any]:
    return {
        "timestamp": datetime.fromtimestamp(snapshot.taken_at, tz=timezone.utc).isoformat(),
        "level": level,
        "event": event,
        "message": message,
        "site": site,
        "cabinet_id": cabinet_id or "",
        "device_id": device_id or cabinet_id or "",
        **fields,
    }


def diff_snapshots(previous: FieldSnapshot | None, current: FieldSnapshot) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    prev_devices = {item.device_id: item for item in (previous.devices if previous else ())}
    prev_cabinets = {item.cabinet_id: item for item in (previous.cabinets if previous else ())}
    prev_switches = {item.switch_id: item for item in (previous.switches if previous else ())}
    prev_uplinks = {item.uplink_id: item for item in (previous.uplinks if previous else ())}

    for uplink in current.uplinks:
        before = prev_uplinks.get(uplink.uplink_id)
        if before is not None and before.up != uplink.up:
            events.append(
                _event(
                    current,
                    level="INFO" if uplink.up else "ERROR",
                    event="uplink_up" if uplink.up else "uplink_down",
                    message=f"Uplink {uplink.uplink_id} {'restored' if uplink.up else 'lost link'}",
                    site=uplink.site,
                    device_id=uplink.uplink_id,
                    uplink_id=uplink.uplink_id,
                )
            )

    for cabinet in current.cabinets:
        before = prev_cabinets.get(cabinet.cabinet_id)
        if before is None:
            continue
        if before.reachable != cabinet.reachable:
            events.append(
                _event(
                    current,
                    level="INFO" if cabinet.reachable else "WARN",
                    event="cabinet_telemetry_restored" if cabinet.reachable else "cabinet_telemetry_lost",
                    message=(
                        f"Cabinet {cabinet.cabinet_id} monitor "
                        f"{'reporting again' if cabinet.reachable else 'silent (MQTT offline or stale telemetry)'}"
                    ),
                    site=cabinet.site,
                    cabinet_id=cabinet.cabinet_id,
                )
            )
        if not (before.reachable and cabinet.reachable):
            # Values of a silent monitor are stale; comparing them would invent transitions.
            continue
        if before.power_supply_ok != cabinet.power_supply_ok:
            events.append(
                _event(
                    current,
                    level="INFO" if cabinet.power_supply_ok else "ERROR",
                    event="mains_restored" if cabinet.power_supply_ok else "mains_lost",
                    message=(
                        f"Cabinet {cabinet.cabinet_id} mains power "
                        f"{'restored' if cabinet.power_supply_ok else 'lost, running on UPS'}"
                    ),
                    site=cabinet.site,
                    cabinet_id=cabinet.cabinet_id,
                    ups_battery_ratio=cabinet.ups_battery_ratio,
                )
            )
        if before.ups_battery_ratio >= UPS_LOW_RATIO > cabinet.ups_battery_ratio and not cabinet.power_supply_ok:
            events.append(
                _event(
                    current,
                    level="WARN",
                    event="ups_battery_low",
                    message=f"Cabinet {cabinet.cabinet_id} UPS battery below {int(UPS_LOW_RATIO * 100)}%",
                    site=cabinet.site,
                    cabinet_id=cabinet.cabinet_id,
                    ups_battery_ratio=cabinet.ups_battery_ratio,
                )
            )
        if before.ups_battery_ratio > 0 and cabinet.ups_battery_ratio == 0 and not cabinet.power_supply_ok:
            events.append(
                _event(
                    current,
                    level="ERROR",
                    event="ups_exhausted",
                    message=f"Cabinet {cabinet.cabinet_id} UPS exhausted, cabinet de-energized",
                    site=cabinet.site,
                    cabinet_id=cabinet.cabinet_id,
                )
            )
        if before.fan_rpm > 0 and cabinet.fan_rpm == 0 and cabinet.power_supply_ok:
            events.append(
                _event(
                    current,
                    level="ERROR",
                    event="fan_stopped",
                    message=f"Cabinet {cabinet.cabinet_id} cooling fan stopped",
                    site=cabinet.site,
                    cabinet_id=cabinet.cabinet_id,
                )
            )
        for threshold in TEMPERATURE_THRESHOLDS:
            if before.temperature_celsius < threshold <= cabinet.temperature_celsius:
                events.append(
                    _event(
                        current,
                        level="WARN" if threshold == TEMPERATURE_THRESHOLDS[0] else "ERROR",
                        event="temperature_threshold_crossed",
                        message=f"Cabinet {cabinet.cabinet_id} temperature above {threshold:.0f}C",
                        site=cabinet.site,
                        cabinet_id=cabinet.cabinet_id,
                        temperature_celsius=cabinet.temperature_celsius,
                    )
                )

    for switch in current.switches:
        before = prev_switches.get(switch.switch_id)
        if before is not None and before.up != switch.up:
            events.append(
                _event(
                    current,
                    level="INFO" if switch.up else "ERROR",
                    event="switch_up" if switch.up else "switch_unreachable",
                    message=f"Switch {switch.switch_id} {'reachable' if switch.up else 'unreachable'}",
                    site=switch.site,
                    cabinet_id=switch.cabinet_id,
                    device_id=switch.switch_id,
                    switch_id=switch.switch_id,
                )
            )

    # Real collectors attach per-device probe findings (probe_stage, stream_ok, rssi, mqtt_status).
    details = current.metadata.get("device_details") or {}
    for device in current.devices:
        before = prev_devices.get(device.device_id)
        if before is not None and before.up != device.up:
            events.append(
                _event(
                    current,
                    level="INFO" if device.up else "ERROR",
                    event="device_up" if device.up else "device_unreachable",
                    message=(
                        f"{device.device_type.capitalize()} {device.device_id} "
                        f"{'reachable again' if device.up else _unreachable_reason(details.get(device.device_id))}"
                    ),
                    site=device.site,
                    cabinet_id=device.cabinet_id,
                    device_id=device.device_id,
                    poe_watts=device.poe_watts,
                    **(details.get(device.device_id) or {}),
                )
            )
    return events


def _unreachable_reason(detail: dict[str, Any] | None) -> str:
    stage = (detail or {}).get("probe_stage")
    if not stage:
        return "unreachable (RTSP/ping timeout)"
    return f"unreachable (probe_stage={stage}, mqtt_status={(detail or {}).get('mqtt_status', 'n/a')})"


def _stdout_sink(line: str) -> None:
    # Flush per event: container stdout is block-buffered and Alloy tails it.
    print(line, flush=True)


class EventEmitter:
    def __init__(self, sink: Callable[[str], None] = _stdout_sink) -> None:
        self.sink = sink
        self._previous: FieldSnapshot | None = None

    def observe(self, snapshot: FieldSnapshot) -> list[dict[str, Any]]:
        events = diff_snapshots(self._previous, snapshot)
        self._previous = snapshot
        for event in events:
            self.sink(json.dumps(event, ensure_ascii=False, sort_keys=True))
        return events

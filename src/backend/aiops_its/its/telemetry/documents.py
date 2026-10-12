# src/backend/aiops_its/its/telemetry/documents.py
"""Flatten a ``FieldSnapshot`` into one time series measurement per topology node.

``meta`` holds the low-cardinality identity of the node (MongoDB buckets by it);
measurements sit at the top level. Like the Prometheus exporter, a node that cannot
be observed gets no measurements -- absent, never zero.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from aiops_its.its.readings import FieldSnapshot

TELEMETRY_COLLECTION = "its_telemetry"


def _present(values: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in values.items() if value is not None}


def snapshot_documents(snapshot: FieldSnapshot) -> list[dict[str, Any]]:
    ts = datetime.fromtimestamp(snapshot.taken_at, tz=timezone.utc)
    docs: list[dict[str, Any]] = []

    for device in snapshot.devices:
        doc: dict[str, Any] = {
            "ts": ts,
            "meta": {
                "kind": "device",
                "id": device.device_id,
                "site": device.site,
                "cabinet_id": device.cabinet_id,
                "device_type": device.device_type,
            },
            "up": device.up,
            **_present({
                "host_reachable": device.host_reachable,
                "rtsp_response_latency_seconds": device.rtsp_response_latency_seconds,
            }),
        }
        if device.up:
            doc.update(
                _present(
                    {
                        "poe_watts": device.poe_watts,
                        "bitrate_kbps": device.bitrate_kbps,
                        "baseline_bitrate_kbps": device.baseline_bitrate_kbps,
                        "fps": device.fps,
                        "frame_drop_ratio": device.frame_drop_ratio,
                    }
                )
            )
            if device.metrics:
                doc["metrics"] = dict(device.metrics)
        docs.append(doc)

    for cabinet in snapshot.cabinets:
        doc = {
            "ts": ts,
            "meta": {"kind": "cabinet", "id": cabinet.cabinet_id, "site": cabinet.site},
            "reachable": cabinet.reachable,
        }
        if cabinet.reachable:
            doc.update(
                power_supply_ok=cabinet.power_supply_ok,
                ups_battery_ratio=cabinet.ups_battery_ratio,
                temperature_celsius=cabinet.temperature_celsius,
                fan_rpm=cabinet.fan_rpm,
            )
        docs.append(doc)

    for switch in snapshot.switches:
        docs.append(
            {
                "ts": ts,
                "meta": {"kind": "switch", "id": switch.switch_id, "site": switch.site, "cabinet_id": switch.cabinet_id},
                "up": switch.up,
            }
        )

    for uplink in snapshot.uplinks:
        docs.append({"ts": ts, "meta": {"kind": "uplink", "id": uplink.uplink_id, "site": uplink.site}, "up": uplink.up})

    return docs

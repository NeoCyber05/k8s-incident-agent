"""Small ITS topology with a custom VMS device type, shared by custom-metric tests."""

from __future__ import annotations

import copy

from aiops_its.its.topology import Topology, parse_topology

VMS_TYPE = {
    "label_vi": "Biển báo điện tử VMS",
    "icon": "signpost",
    "poe_watts": 25,
    "allowed_actions": ["reboot_device"],
    "metrics": [
        {
            "key": "pixel_fault_pct",
            "label_vi": "Điểm ảnh lỗi",
            "unit": "%",
            "direction": "above",
            "warning": 5,
            "critical": 15,
            "sim": {"normal": [0, 2], "fault": [20, 40]},
        },
        {"key": "brightness_pct", "label_vi": "Độ sáng", "unit": "%", "direction": "below", "warning": 40, "critical": 20},
    ],
}

DOCUMENT = {
    "device_types": {
        "camera": {"label_vi": "Camera giám sát", "icon": "cctv", "poe_watts": 9.5,
                   "allowed_actions": ["reboot_device", "reset_poe_port"]},
        "vms": VMS_TYPE,
    },
    "sites": {
        "s1": {
            "display_name": "Site 1",
            "uplinks": {"UP-1": {"kind": "fiber"}},
            "cabinets": {"CB-1": {"switches": {"SW-1": {"uplink": "UP-1", "ports": {1: "CAM-1", 2: "VMS-1"}}}}},
        }
    },
    "devices": {"CAM-1": {"type": "camera"}, "VMS-1": {"type": "vms"}},
}


def document() -> dict:
    return copy.deepcopy(DOCUMENT)


def topology(doc: dict | None = None) -> Topology:
    return parse_topology(doc if doc is not None else document())

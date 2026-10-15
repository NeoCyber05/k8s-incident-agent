"""ITS device-type catalog: what each device type measures and which values mean trouble.

The catalog is part of the inventory document (``device_types:``). Health,
alerting, the live map and the agent read thresholds from here, so adding a
device type never requires a code change.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import re
from typing import Any, Literal

from aiops_its.its.field_client import FIELD_ACTIONS

Direction = Literal["above", "below"]
MetricLevel = Literal["ok", "warning", "critical"]
DeviceFamily = Literal["ip_camera", "signal_controller", "vms", "sensor", "generic"]
DEVICE_FAMILIES: tuple[str, ...] = ("ip_camera", "signal_controller", "vms", "sensor", "generic")
# PoE devices lose power on switch failure; separately powered devices lose backhaul.
FailureEffect = Literal["down", "unreachable"]
FAILURE_EFFECTS: tuple[str, ...] = ("down", "unreachable")

_CODE_RE = re.compile(r"^[a-z][a-z0-9_]{1,31}$")
_METRIC_KEY_RE = re.compile(r"^[a-z][a-z0-9_]{0,47}$")

DEVICE_ICONS = frozenset({"cctv", "scan-line", "radio", "traffic-cone", "signpost", "cloud-sun", "gauge", "cpu"})
# Types whose health rules live in code (camera bitrate/lens); only label and icon are editable.
BUILTIN_TYPE_CODES = frozenset({"camera"})
MAX_POE_WATTS = 90.0

DEFAULT_DEVICE_TYPES: dict[str, dict[str, Any]] = {
    "camera": {
        "label_vi": "Camera giám sát",
        "icon": "cctv",
        "poe_watts": 9.5,
        "allowed_actions": ["reboot_device", "reset_poe_port"],
        "metrics": [],
    },
    "sensor": {
        "label_vi": "Bộ đếm lưu lượng",
        "icon": "radio",
        "poe_watts": 3.5,
        "allowed_actions": ["reboot_device", "reset_poe_port"],
        "metrics": [],
    },
    "controller": {
        "label_vi": "Bộ điều khiển đèn tín hiệu",
        "icon": "traffic-cone",
        "poe_watts": 3.5,
        "allowed_actions": ["reboot_device", "reset_poe_port"],
        "metrics": [],
    },
}


class TopologyConfigurationError(ValueError):
    """Raised when the ITS topology or device catalog is missing or inconsistent."""


@dataclass(frozen=True)
class MetricSpec:
    key: str
    label_vi: str
    unit: str
    direction: Direction
    warning: float
    critical: float
    sim_normal: tuple[float, float] | None = None
    sim_fault: tuple[float, float] | None = None
    meaning: Literal["device_health", "environment"] = "device_health"

    def _worse(self, value: float, limit: float) -> bool:
        return value > limit if self.direction == "above" else value < limit

    def level(self, value: float) -> MetricLevel:
        if self._worse(value, self.critical):
            return "critical"
        if self._worse(value, self.warning):
            return "warning"
        return "ok"

    def as_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "key": self.key,
            "label_vi": self.label_vi,
            "unit": self.unit,
            "direction": self.direction,
            "warning": self.warning,
            "critical": self.critical,
            "meaning": self.meaning,
        }
        sim = {}
        if self.sim_normal is not None:
            sim["normal"] = list(self.sim_normal)
        if self.sim_fault is not None:
            sim["fault"] = list(self.sim_fault)
        if sim:
            data["sim"] = sim
        return data


@dataclass(frozen=True)
class DeviceTypeSpec:
    code: str
    label_vi: str
    icon: str
    poe_watts: float
    allowed_actions: tuple[str, ...]
    metrics: tuple[MetricSpec, ...]
    builtin: bool
    family: DeviceFamily = "generic"
    switch_loss_effect: FailureEffect = "down"

    def metric(self, key: str) -> MetricSpec | None:
        return next((metric for metric in self.metrics if metric.key == key), None)

    def as_dict(self) -> dict[str, Any]:
        """Document form (as stored under ``device_types.<code>``)."""
        return {
            "label_vi": self.label_vi,
            "icon": self.icon,
            "poe_watts": self.poe_watts,
            "allowed_actions": list(self.allowed_actions),
            "metrics": [metric.as_dict() for metric in self.metrics],
            "family": self.family,
            "switch_loss_effect": self.switch_loss_effect,
        }

    def as_public_dict(self) -> dict[str, Any]:
        return {"code": self.code, "builtin": self.builtin, **self.as_dict()}


def _number(value: Any, where: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TopologyConfigurationError(f"{where} must be a number")
    return float(value)


def _range(value: Any, where: str) -> tuple[float, float] | None:
    if value is None:
        return None
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise TopologyConfigurationError(f"{where} must be [min, max]")
    low, high = _number(value[0], where), _number(value[1], where)
    if low > high:
        raise TopologyConfigurationError(f"{where} must be [min, max] with min <= max")
    return low, high


def _metric(code: str, raw: Any) -> MetricSpec:
    if not isinstance(raw, Mapping):
        raise TopologyConfigurationError(f"device type {code}: each metric must be a mapping")
    key = str(raw.get("key", "")).strip()
    where = f"device type {code} metric {key or '?'}"
    if not _METRIC_KEY_RE.fullmatch(key):
        raise TopologyConfigurationError(f"device type {code}: invalid metric key {raw.get('key')!r}")
    direction = raw.get("direction")
    if direction not in ("above", "below"):
        raise TopologyConfigurationError(f"{where}: direction must be 'above' or 'below'")
    warning = _number(raw.get("warning"), f"{where}.warning")
    critical = _number(raw.get("critical"), f"{where}.critical")
    meaning = raw.get("meaning", "device_health")
    if meaning not in ("device_health", "environment"):
        raise TopologyConfigurationError(f"{where}.meaning must be device_health or environment")
    if (direction == "above" and warning > critical) or (direction == "below" and warning < critical):
        raise TopologyConfigurationError(f"{where}: warning must not be worse than critical")
    sim = raw.get("sim") or {}
    if not isinstance(sim, Mapping):
        raise TopologyConfigurationError(f"{where}.sim must be a mapping")
    return MetricSpec(
        key=key,
        label_vi=str(raw.get("label_vi") or key),
        unit=str(raw.get("unit") or ""),
        direction=direction,
        warning=warning,
        critical=critical,
        sim_normal=_range(sim.get("normal"), f"{where}.sim.normal"),
        sim_fault=_range(sim.get("fault"), f"{where}.sim.fault"),
        meaning=meaning,
    )


def _device_type(code: str, raw: Any) -> DeviceTypeSpec:
    if not isinstance(raw, Mapping):
        raise TopologyConfigurationError(f"device type {code} must be a mapping")
    icon = str(raw.get("icon") or "cpu")
    if icon not in DEVICE_ICONS:
        raise TopologyConfigurationError(f"device type {code}: icon must be one of {sorted(DEVICE_ICONS)}")
    poe_watts = _number(raw.get("poe_watts", 0), f"device type {code}.poe_watts")
    if not 0 <= poe_watts <= MAX_POE_WATTS:
        raise TopologyConfigurationError(f"device type {code}: poe_watts must be between 0 and {MAX_POE_WATTS}")
    actions = raw.get("allowed_actions") or []
    if not isinstance(actions, (list, tuple)) or not set(actions) <= FIELD_ACTIONS:
        raise TopologyConfigurationError(
            f"device type {code}: allowed_actions must be a subset of {sorted(FIELD_ACTIONS)}"
        )
    raw_metrics = raw.get("metrics") or []
    if not isinstance(raw_metrics, (list, tuple)):
        raise TopologyConfigurationError(f"device type {code}: metrics must be a list")
    metrics = tuple(_metric(code, item) for item in raw_metrics)
    keys = [metric.key for metric in metrics]
    if len(keys) != len(set(keys)):
        raise TopologyConfigurationError(f"device type {code}: duplicate metric key")
    family = raw.get("family")
    if family is None:
        family = "ip_camera" if code == "camera" else "generic"
    if family not in DEVICE_FAMILIES:
        raise TopologyConfigurationError(f"device type {code}: family must be one of {list(DEVICE_FAMILIES)}")
    effect = raw.get("switch_loss_effect")
    if effect is None:
        effect = "down" if poe_watts > 0 else "unreachable"
    if effect not in FAILURE_EFFECTS:
        raise TopologyConfigurationError(f"device type {code}: switch_loss_effect must be 'down' or 'unreachable'")
    return DeviceTypeSpec(
        code=code,
        label_vi=str(raw.get("label_vi") or code),
        icon=icon,
        poe_watts=poe_watts,
        allowed_actions=tuple(sorted(set(actions))),
        metrics=metrics,
        builtin=code in BUILTIN_TYPE_CODES,
        family=family,
        switch_loss_effect=effect,
    )


def parse_device_types(document: Any) -> dict[str, DeviceTypeSpec]:
    """Validate the ``device_types:`` block; ``None`` means the default catalog."""
    if document is None:
        document = DEFAULT_DEVICE_TYPES
    if not isinstance(document, Mapping):
        raise TopologyConfigurationError("device_types must be a mapping")
    types: dict[str, DeviceTypeSpec] = {}
    for raw_code, raw in document.items():
        code = str(raw_code).strip()
        if not _CODE_RE.fullmatch(code):
            raise TopologyConfigurationError(f"device type {raw_code!r}: invalid code")
        types[code] = _device_type(code, raw)
    if not BUILTIN_TYPE_CODES <= set(types):
        raise TopologyConfigurationError("device_types must define the built-in 'camera' type")
    return types

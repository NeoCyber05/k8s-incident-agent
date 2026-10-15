"""IoT/ITS fault taxonomy and deterministic non-agent mitigation playbook."""

from __future__ import annotations

from collections.abc import Iterable, Mapping

LAYERS: tuple[str, ...] = ("environment_physical", "power_electrical", "network_link", "device_hardware")
LAYER_LABELS: dict[str, str] = {
    "environment_physical": "Environment/Physical",
    "power_electrical": "Power/Electrical",
    "network_link": "Network/Link",
    "device_hardware": "Device/Hardware",
}
# LinkDown and EnvironmentalExceedance cover link loss and measured hazards
# in addition to the six fault types enumerated in the benchmark specification.
FAULT_TYPES: tuple[str, ...] = (
    "SensorDrift", "StuckValue", "TelemetryMissing", "HardwareFreeze", "PortFlapping", "PowerLoss",
    "LinkDown", "EnvironmentalExceedance",
)
WORK_ORDER = "create_field_work_order"
REMOTE_ACTIONS: tuple[str, ...] = ("reset_poe_port", "reboot_device", "switch_uplink_failover")
MITIGATION_ACTIONS: tuple[str, ...] = (*REMOTE_ACTIONS, WORK_ORDER)

_ENVIRONMENT = ("environment_physical", "EnvironmentalExceedance")
_BY_ALERT: dict[str, tuple[str, str]] = {
    "ITSCabinetPowerFailure": ("power_electrical", "PowerLoss"),
    "ITSCabinetUpsExhaustionPredicted": ("power_electrical", "PowerLoss"),
    "ITSUplinkDown": ("network_link", "LinkDown"),
    "ITSSwitchDown": ("network_link", "LinkDown"),
    "ITSCameraOffline": ("device_hardware", "HardwareFreeze"),
    "ITSDeviceOffline": ("device_hardware", "HardwareFreeze"),
    "ITSCameraFrameDrop": ("network_link", "PortFlapping"),
    "ITSCabinetOverheating": _ENVIRONMENT,
    "ITSCabinetOverheatingCritical": _ENVIRONMENT,
    "ITSCabinetOverheatPredicted": _ENVIRONMENT,
}


def classify_alert(name: str, labels: Mapping[str, object]) -> tuple[str | None, str | None]:
    """Classify one alert without telemetry history or topology.

    Held samples and missing samples both raise data_age_seconds; the alert
    alone cannot distinguish them, so both report TelemetryMissing.
    """
    if name in ("ITSDeviceMetricCritical", "ITSDeviceMetricWarning"):
        metric = labels.get("metric")
        if metric == "reference_error_pct":
            return "device_hardware", "SensorDrift"
        if metric == "data_age_seconds":
            return "device_hardware", "TelemetryMissing"
        if labels.get("meaning") == "environment":
            return _ENVIRONMENT
        return "device_hardware", "HardwareFreeze"
    return _BY_ALERT.get(name, (None, None))


def static_playbook(name: str, labels: Mapping[str, object], *, allowed_actions: Iterable[str]) -> str:
    """Choose an allowed remote action from the alert name, else a field work order."""
    allowed = set(allowed_actions)
    if name in ("ITSCameraOffline", "ITSDeviceOffline"):
        for action in ("reset_poe_port", "reboot_device"):
            if action in allowed:
                return action
    if name == "ITSCameraFrameDrop" and "reboot_device" in allowed:
        return "reboot_device"
    return WORK_ORDER

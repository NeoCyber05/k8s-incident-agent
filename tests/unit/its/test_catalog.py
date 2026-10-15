from __future__ import annotations

import copy

import pytest

from aiops_its.its.catalog import (
    DEFAULT_DEVICE_TYPES,
    MetricSpec,
    TopologyConfigurationError,
    parse_device_types,
)

VMS = {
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


def catalog(**extra):
    return {**copy.deepcopy(DEFAULT_DEVICE_TYPES), **extra}


def test_missing_block_falls_back_to_default_catalog():
    types = parse_device_types(None)
    assert set(types) == {"camera", "sensor", "controller"}
    assert types["camera"].builtin is True
    assert types["sensor"].builtin is False


def test_custom_type_is_parsed_with_metrics():
    spec = parse_device_types(catalog(vms=VMS))["vms"]
    assert spec.label_vi == "Biển báo điện tử VMS"
    assert spec.icon == "signpost"
    assert spec.allowed_actions == ("reboot_device",)
    pixel = spec.metric("pixel_fault_pct")
    assert pixel is not None
    assert pixel.sim_normal == (0.0, 2.0)
    assert pixel.sim_fault == (20.0, 40.0)
    assert spec.metric("brightness_pct").sim_normal is None


@pytest.mark.parametrize(
    ("value", "level"),
    [(1, "ok"), (5, "ok"), (6, "warning"), (15, "warning"), (16, "critical")],
)
def test_above_metric_levels(value, level):
    metric = MetricSpec(key="x", label_vi="x", unit="", direction="above", warning=5, critical=15)
    assert metric.level(value) == level


@pytest.mark.parametrize(("value", "level"), [(50, "ok"), (39, "warning"), (19, "critical")])
def test_below_metric_levels(value, level):
    metric = MetricSpec(key="x", label_vi="x", unit="", direction="below", warning=40, critical=20)
    assert metric.level(value) == level


def test_as_dict_round_trips():
    spec = parse_device_types(catalog(vms=VMS))["vms"]
    again = parse_device_types(catalog(vms=spec.as_dict()))["vms"]
    assert again == spec


def test_family_defaults_camera_to_ip_camera_and_others_to_generic():
    types = parse_device_types(None)
    assert types["camera"].family == "ip_camera"
    assert types["sensor"].family == "generic"


def test_switch_loss_effect_defaults_from_poe():
    types = parse_device_types({"camera": {"poe_watts": 9.5}, "vms": {"poe_watts": 0}})
    assert types["camera"].switch_loss_effect == "down"
    assert types["vms"].switch_loss_effect == "unreachable"


def test_family_and_effect_can_be_declared_and_serialized():
    types = parse_device_types({
        "camera": {"poe_watts": 9.5},
        "traffic_camera": {"poe_watts": 12, "family": "ip_camera"},
        "controller": {"poe_watts": 3.5, "family": "signal_controller", "switch_loss_effect": "unreachable"},
    })
    assert types["traffic_camera"].family == "ip_camera"
    assert types["controller"].switch_loss_effect == "unreachable"
    public = types["controller"].as_public_dict()
    assert public["family"] == "signal_controller"
    assert public["switch_loss_effect"] == "unreachable"
    assert parse_device_types({"camera": {}, "controller": types["controller"].as_dict()})["controller"] == types["controller"]


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ({"family": "drone"}, "family must be one of"),
        ({"family": ""}, "family must be one of"),
        ({"family": False}, "family must be one of"),
        ({"switch_loss_effect": "maybe"}, "switch_loss_effect must be"),
        ({"switch_loss_effect": ""}, "switch_loss_effect must be"),
        ({"switch_loss_effect": False}, "switch_loss_effect must be"),
    ],
)
def test_invalid_family_or_effect_is_rejected(raw, message):
    with pytest.raises(TopologyConfigurationError, match=message):
        parse_device_types({"camera": {}, "x_type": raw})


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda t: t.update({"Bad-Code": VMS}), "invalid code"),
        (lambda t: t.pop("camera"), "built-in 'camera'"),
        (lambda t: t.update({"vms": {**VMS, "icon": "rocket"}}), "icon"),
        (lambda t: t.update({"vms": {**VMS, "allowed_actions": ["format_disk"]}}), "allowed_actions"),
        (lambda t: t.update({"vms": {**VMS, "poe_watts": -1}}), "poe_watts"),
        (
            lambda t: t.update({"vms": {**VMS, "metrics": [VMS["metrics"][0], VMS["metrics"][0]]}}),
            "duplicate metric",
        ),
        (
            lambda t: t.update({"vms": {**VMS, "metrics": [{**VMS["metrics"][0], "warning": 20}]}}),
            "warning must not be worse than critical",
        ),
        (
            lambda t: t.update({"vms": {**VMS, "metrics": [{**VMS["metrics"][1], "warning": 10}]}}),
            "warning must not be worse than critical",
        ),
        (
            lambda t: t.update({"vms": {**VMS, "metrics": [{**VMS["metrics"][0], "direction": "sideways"}]}}),
            "direction",
        ),
        (
            lambda t: t.update({"vms": {**VMS, "metrics": [{**VMS["metrics"][0], "key": "Pixel Fault"}]}}),
            "metric key",
        ),
        (
            lambda t: t.update({"vms": {**VMS, "metrics": [{**VMS["metrics"][0], "sim": {"normal": [5, 1]}}]}}),
            "sim.normal",
        ),
        (
            lambda t: t.update({"vms": {**VMS, "metrics": [{**VMS["metrics"][0], "warning": True}]}}),
            "warning",
        ),
    ],
)
def test_invalid_catalog_fails_fast(mutate, message):
    types = catalog()
    mutate(types)
    with pytest.raises(TopologyConfigurationError, match=message):
        parse_device_types(types)

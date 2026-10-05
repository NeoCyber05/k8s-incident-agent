from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from aiops_its.its.inhibition import (
    InhibitionConfigurationError,
    ScopedAlert,
    TopologyInhibitionPolicy,
    default_inhibition_rules_path,
    load_inhibition_rules,
    parse_inhibition_rules,
)
from aiops_its.its.topology import default_topology_path, load_topology

T0 = datetime(2026, 9, 28, 8, 0, tzinfo=timezone.utc)


@pytest.fixture
def policy():
    return TopologyInhibitionPolicy(
        load_topology(default_topology_path()),
        load_inhibition_rules(default_inhibition_rules_path()),
    )


def alert(alert_id, name, node, offset=0, active=True):
    return ScopedAlert(alert_id, name, node, T0 + timedelta(seconds=offset), active)


def test_camera_offline_without_upstream_cause_is_root(policy):
    roles = policy.assign_roles([alert("c2", "ITSCameraOffline", "CAM-02")])
    assert roles["c2"].role == "root"


def test_cabinet_power_failure_makes_its_cameras_symptoms(policy):
    roles = policy.assign_roles(
        [
            alert("cb", "ITSCabinetPowerFailure", "CB-01"),
            alert("c1", "ITSCameraOffline", "CAM-01", 20),
            alert("c2", "ITSCameraOffline", "CAM-02", 21),
            alert("s1", "ITSDeviceOffline", "IOT-01", 22),
        ]
    )
    assert roles["cb"].role == "root"
    for alert_id in ("c1", "c2", "s1"):
        assert roles[alert_id].role == "symptom"
        assert roles[alert_id].cause_alert_id == "cb"
        assert roles[alert_id].rule == "cabinet_power_outage"


def test_roles_do_not_depend_on_arrival_order(policy):
    items = [
        alert("c1", "ITSCameraOffline", "CAM-01", -30),
        alert("cb", "ITSCabinetPowerFailure", "CB-01", 0),
    ]
    assert policy.assign_roles(items) == policy.assign_roles(list(reversed(items)))
    assert policy.assign_roles(items)["c1"].role == "symptom"


def test_cause_in_another_cabinet_does_not_inhibit(policy):
    roles = policy.assign_roles(
        [
            alert("cb2", "ITSCabinetPowerFailure", "CB-02"),
            alert("c1", "ITSCameraOffline", "CAM-01"),
        ]
    )
    assert roles["c1"].role == "root"


def test_most_upstream_cause_wins_over_intermediate_symptom(policy):
    roles = policy.assign_roles(
        [
            alert("sw", "ITSSwitchDown", "SW-01", 5),
            alert("cb", "ITSCabinetPowerFailure", "CB-01", 10),
            alert("c1", "ITSCameraOffline", "CAM-01", 1),
        ]
    )
    assert roles["sw"].cause_alert_id == "cb"
    assert roles["c1"].cause_alert_id == "cb"


def test_uplink_cut_explains_switch_and_devices(policy):
    roles = policy.assign_roles(
        [
            alert("up", "ITSUplinkDown", "FIBER-NTS-01"),
            alert("sw", "ITSSwitchDown", "SW-01"),
            alert("c1", "ITSCameraOffline", "CAM-01"),
        ]
    )
    assert roles["up"].role == "root"
    assert roles["sw"].rule == "uplink_cut"
    assert roles["c1"].cause_alert_id == "up"


def test_recently_resolved_cause_keeps_symptom_but_gets_no_role(policy):
    roles = policy.assign_roles(
        [
            alert("cb", "ITSCabinetPowerFailure", "CB-01", active=False),
            alert("c1", "ITSCameraOffline", "CAM-01"),
        ]
    )
    assert "cb" not in roles
    assert roles["c1"].role == "symptom"


def test_non_target_alerts_are_never_symptoms(policy):
    roles = policy.assign_roles(
        [
            alert("cb", "ITSCabinetPowerFailure", "CB-01"),
            alert("heat", "ITSCabinetOverheating", "CB-01"),
            alert("lens", "ITSCameraLensDegradationPredicted", "CAM-01"),
        ]
    )
    assert roles["heat"].role == "root"
    assert roles["lens"].role == "root"


def test_unknown_nodes_are_roots(policy):
    roles = policy.assign_roles(
        [alert("cb", "ITSCabinetPowerFailure", "CB-01"), alert("x", "ITSCameraOffline", None)]
    )
    assert roles["x"].role == "root"


@pytest.mark.parametrize(
    "document, message",
    [
        ({"rules": [{"name": "a", "source_alerts": ["A"]}]}, "needs source_alerts"),
        ({"rules": [{"name": "a", "source_alerts": ["A"], "target_alerts": ["A"]}]}, "both source"),
        (
            {"rules": [{"name": "a", "source_alerts": ["A"], "target_alerts": ["B"], "relation": "same_label"}]},
            "unsupported relation",
        ),
        (
            {
                "rules": [
                    {"name": "a", "source_alerts": ["A"], "target_alerts": ["B"]},
                    {"name": "a", "source_alerts": ["C"], "target_alerts": ["D"]},
                ]
            },
            "unique name",
        ),
    ],
)
def test_invalid_rules_are_rejected(document, message):
    with pytest.raises(InhibitionConfigurationError, match=message):
        parse_inhibition_rules(document)

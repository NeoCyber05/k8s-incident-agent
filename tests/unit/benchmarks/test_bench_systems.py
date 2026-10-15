import pytest

from aiops_its.benchmarks.its.models import FiredAlert
from aiops_its.benchmarks.its.systems import (
    AiopsTopologySystem,
    BaselineAlertmanager,
    RuleBasedCorrelation,
    build_systems,
    nodes_mentioned,
)
from aiops_its.its.inhibition import default_inhibition_rules_path, load_inhibition_rules
from aiops_its.its.topology import default_topology_path, load_topology


@pytest.fixture(scope="module")
def topology():
    return load_topology(default_topology_path(), profile='small')


@pytest.fixture(scope="module")
def rules():
    return load_inhibition_rules(default_inhibition_rules_path())


def alert(alert_id, name, node, site, fired_at, **labels):
    return FiredAlert(alert_id, name, {"site": site, **labels}, node, site, fired_at, fired_at)


def power_cascade():
    return [
        alert("a1", "ITSCabinetPowerFailure", "CB-01", "nga-tu-so", 15, cabinet_id="CB-01"),
        alert("a2", "ITSSwitchDown", "SW-01", "nga-tu-so", 80, switch_id="SW-01", cabinet_id="CB-01"),
        alert("a3", "ITSCameraOffline", "CAM-01", "nga-tu-so", 90, device_id="CAM-01", cabinet_id="CB-01"),
        alert("a4", "ITSCameraOffline", "CAM-02", "nga-tu-so", 90, device_id="CAM-02", cabinet_id="CB-01"),
    ]


def test_baseline_notifies_everything(topology):
    verdict = BaselineAlertmanager(topology).evaluate(power_cascade())
    assert verdict.notifications == 4 and verdict.incidents == 4 and verdict.symptoms == 0
    assert verdict.ranking["nga-tu-so"][0] == "CB-01"
    assert verdict.detected_at == 15


def test_rule_based_inhibits_by_equal_labels(topology):
    verdict = RuleBasedCorrelation(topology).evaluate(power_cascade())
    assert verdict.notifications == 1 and verdict.symptoms == 3 and verdict.incidents == 1
    assert verdict.ranking["nga-tu-so"][0] == "CB-01"


def test_aiops_uses_topology(topology, rules):
    verdict = AiopsTopologySystem(topology, rules).evaluate(power_cascade())
    assert verdict.notifications == 1 and verdict.symptoms == 3 and verdict.incidents == 1
    assert verdict.ranking["nga-tu-so"][:2] == ("CB-01", "SW-01")
    assert verdict.notified_nodes == ("CB-01",)


def test_out_of_order_symptoms_notify_before_cause(topology, rules):
    alerts = [
        alert("a1", "ITSCameraOffline", "CAM-01", "nga-tu-so", 30, device_id="CAM-01", cabinet_id="CB-01"),
        alert("a2", "ITSCabinetPowerFailure", "CB-01", "nga-tu-so", 60, cabinet_id="CB-01"),
    ]
    verdict = AiopsTopologySystem(topology, rules).evaluate(alerts)
    assert verdict.notifications == 2  # the camera was a root when it arrived
    assert verdict.symptoms == 1  # but is a symptom in the final picture
    assert verdict.ranking["nga-tu-so"][0] == "CB-01"


def test_rule_based_over_suppresses_independent_fault_in_same_site(topology, rules):
    """Mai Dịch: LTE-MD-01 feeds only SW-07; CAM-11 hangs on SW-06 (FIBER-MD-01)."""
    alerts = [
        alert("a1", "ITSUplinkDown", "LTE-MD-01", "mai-dich", 15, uplink_id="LTE-MD-01"),
        alert("a2", "ITSCameraOffline", "CAM-11", "mai-dich", 30, device_id="CAM-11", cabinet_id="CB-06"),
    ]
    rule = RuleBasedCorrelation(topology).evaluate(alerts)
    aiops = AiopsTopologySystem(topology, rules).evaluate(alerts)
    assert "CAM-11" not in rule.notified_nodes
    assert set(aiops.notified_nodes) == {"LTE-MD-01", "CAM-11"}


def test_collector_alert_has_global_incident(topology, rules):
    alerts = [FiredAlert("a1", "ITSCollectorDown", {"job": "its-devices"}, None, None, 60, 90)]
    for system in build_systems(topology, rules):
        verdict = system.evaluate(alerts)
        assert verdict.incidents == 1 and verdict.ranking == {}


def test_nodes_mentioned_respects_id_boundaries(topology):
    text = "Patient-0 là CB-01; CAM-01 và CAM-010 chỉ là triệu chứng. SW-01 vẫn tốt."
    assert nodes_mentioned([text], topology, "nga-tu-so") == ("CB-01", "CAM-01", "SW-01")


def test_correlating_systems_expose_masked_nodes(topology, rules):
    cab, site = topology.cabinet_of("CAM-01"), topology.site_of("CAM-01")
    power = FiredAlert("p", "ITSCabinetPowerFailure", {"cabinet_id": cab, "site": site}, cab, site, 0, 15)
    cam = FiredAlert(
        "c", "ITSCameraOffline", {"cabinet_id": cab, "device_id": "CAM-01", "site": site}, "CAM-01", site, 0, 30
    )
    assert "CAM-01" in RuleBasedCorrelation(topology).evaluate([power, cam]).symptom_nodes
    aiops = AiopsTopologySystem(topology, rules)
    assert "CAM-01" in aiops.evaluate([power, cam]).symptom_nodes
    assert BaselineAlertmanager(topology).evaluate([power, cam]).symptom_nodes == ()

"""Public IoT2 classification, mitigation and prediction contracts."""

import importlib

import pytest

from aiops_its.benchmarks.its import models


@pytest.mark.parametrize(
    ("name", "labels", "expected"),
    [
        ("ITSCabinetPowerFailure", {}, ("power_electrical", "PowerLoss")),
        ("ITSCabinetUpsExhaustionPredicted", {}, ("power_electrical", "PowerLoss")),
        ("ITSUplinkDown", {}, ("network_link", "LinkDown")),
        ("ITSSwitchDown", {}, ("network_link", "LinkDown")),
        ("ITSCameraOffline", {}, ("device_hardware", "HardwareFreeze")),
        ("ITSDeviceOffline", {}, ("device_hardware", "HardwareFreeze")),
        ("ITSCameraFrameDrop", {}, ("network_link", "PortFlapping")),
        ("ITSCabinetOverheating", {}, ("environment_physical", "EnvironmentalExceedance")),
        ("ITSCabinetOverheatingCritical", {}, ("environment_physical", "EnvironmentalExceedance")),
        ("ITSCabinetOverheatPredicted", {}, ("environment_physical", "EnvironmentalExceedance")),
        ("ITSDeviceMetricCritical", {"metric": "reference_error_pct"}, ("device_hardware", "SensorDrift")),
        ("ITSDeviceMetricWarning", {"metric": "data_age_seconds"}, ("device_hardware", "TelemetryMissing")),
        ("ITSDeviceMetricCritical", {"meaning": "environment"}, ("environment_physical", "EnvironmentalExceedance")),
        ("ITSDeviceMetricWarning", {"metric": "temperature", "meaning": "environment"}, ("environment_physical", "EnvironmentalExceedance")),
        ("ITSDeviceMetricWarning", {"metric": "reference_error_pct", "meaning": "environment"}, ("device_hardware", "SensorDrift")),
        ("ITSDeviceMetricCritical", {"metric": "data_age_seconds", "meaning": "environment"}, ("device_hardware", "TelemetryMissing")),
        ("ITSDeviceMetricWarning", {"metric": "temperature", "meaning": "device_health"}, ("device_hardware", "HardwareFreeze")),
        ("ITSDeviceMetricCritical", {}, ("device_hardware", "HardwareFreeze")),
        ("ITSUnknown", {"meaning": "environment"}, (None, None)),
        ("CameraOffline", {}, (None, None)),
    ],
)
def test_classify_alert(name, labels, expected):
    taxonomy = importlib.import_module("aiops_its.benchmarks.its.taxonomy")
    assert taxonomy.classify_alert(name, labels) == expected


@pytest.mark.parametrize(
    ("name", "allowed", "expected"),
    [
        ("ITSCameraOffline", ("reset_poe_port", "reboot_device"), "reset_poe_port"),
        ("ITSDeviceOffline", ("reboot_device",), "reboot_device"),
        ("ITSDeviceOffline", (), "create_field_work_order"),
        ("ITSCameraFrameDrop", ("reset_poe_port", "reboot_device"), "reboot_device"),
        ("ITSCameraFrameDrop", ("reset_poe_port",), "create_field_work_order"),
        ("ITSUplinkDown", ("switch_uplink_failover",), "create_field_work_order"),
        ("ITSUnknown", ("reset_poe_port", "reboot_device"), "create_field_work_order"),
    ],
)
def test_static_playbook_uses_alert_and_allowed_actions_only(name, allowed, expected):
    taxonomy = importlib.import_module("aiops_its.benchmarks.its.taxonomy")
    labels = {"fault_type": "PowerLoss", "meaning": "environment"}
    assert taxonomy.static_playbook(name, labels, allowed_actions=allowed) == expected


def test_legacy_positional_models_remain_compatible():
    verdict = models.SystemVerdict(models.AIOPS, 1, ("n",), 1, 0, {"s": ("n",)}, 30)
    assert verdict.detected_at == 30
    assert verdict.symptom_nodes == ()
    root = models.ExpectedRoot("n", frozenset({"ITSDeviceOffline"}), "s", 2, "metric", "meaning")
    assert root.layer is None
    assert root.fault_type is None
    case = models.BenchmarkCase("case", "title", "named", "device", "easy", ())
    assert case.family is None
    assert case.mitigation is None


def test_valid_action_ratio_distinguishes_no_calls_from_zero_valid_calls():
    assert models.Operations().valid_action_ratio is None
    assert models.Operations(tool_calls=4, valid_tool_calls=3).valid_action_ratio == 0.75
    assert models.Operations(tool_calls=4).valid_action_ratio == 0.0


def test_prediction_defaults_keep_unknown_results_and_isolate_mutable_state():
    prediction = models.TaskPrediction(models.AIOPS)
    other = models.TaskPrediction(models.AIOPS)
    assert prediction.detected is None
    assert prediction.detected_at is None
    assert prediction.localized_at is None
    assert prediction.analysed_at is None
    assert prediction.reasoning is None
    assert prediction.mitigation is None
    assert prediction.judge is None
    assert prediction.symptoms == ()
    assert prediction.findings == ()
    prediction.ranking_by_site["s"] = ("n",)
    prediction.operations.tool_calls = 4
    assert other.ranking_by_site == {}
    assert other.operations.tool_calls == 0
    assert prediction.operations.cost_usd is None
    outcome = models.MitigationOutcome()
    assert outcome.verified_healthy is None
    assert outcome.actions == ()
    assert outcome.executed_at is None
    assert outcome.verified_at is None
    assert outcome.side_effect_nodes == ()
    assert outcome.invalid is False


def test_prediction_records_ground_truth_analysis_and_mitigation():
    mitigation = models.ExpectedMitigation("reboot_device", "n")
    root = models.ExpectedRoot("n", frozenset(), "s", layer="device_hardware", fault_type="HardwareFreeze")
    case = models.BenchmarkCase("case", "title", "named", "device", "easy", (), roots=(root,), family="iot2", mitigation=mitigation)
    finding = models.Finding("n", "device_hardware", "HardwareFreeze")
    outcome = models.MitigationOutcome(actions=(("reboot_device", "n"),), executed_at=10, verified_at=20, verified_healthy=True)
    judge = models.JudgeScore({"correctness": 5}, 5.0, "Correct cause", "offline-test")
    prediction = models.TaskPrediction(models.AIOPS, findings=(finding,), mitigation=outcome, judge=judge)
    assert case.mitigation.target == prediction.findings[0].node
    assert case.roots[0].fault_type == prediction.findings[0].fault_type
    assert prediction.mitigation.verified_healthy is True
    assert prediction.judge.scores["correctness"] == 5

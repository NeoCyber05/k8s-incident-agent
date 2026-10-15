import pytest
from dataclasses import replace

from aiops_its.benchmarks.its.models import (
    BenchmarkCase, ExpectedMitigation, ExpectedRoot, FiredAlert, Finding, MitigationOutcome, TaskPrediction,
)
from aiops_its.benchmarks.its.stats import bootstrap_ci, paired_delta
from aiops_its.benchmarks.its.task_eval import evaluate, summarize
from aiops_its.benchmarks.its.taxonomy import WORK_ORDER
from aiops_its.its.topology import default_topology_path, load_topology
from tests.unit.benchmarks.iot2_fixtures import quiet_case

SENSOR = "TEMPERATURE_HUMIDITY-06"


@pytest.fixture(scope="module")
def topology():
    return load_topology(default_topology_path(), profile="small")


def _two_roots():
    return BenchmarkCase("iot2/t/two", "two", "generated", "network", "hard", (), roots=(
        ExpectedRoot("SW-06", frozenset({"ITSSwitchDown"}), "mai-dich", layer="network_link", fault_type="LinkDown"),
        ExpectedRoot(SENSOR, frozenset({"ITSDeviceMetricCritical"}), "mai-dich", fault_start_s=30,
                     layer="device_hardware", fault_type="StuckValue"),
    ), mitigation=ExpectedMitigation(WORK_ORDER, "SW-06"), family="switch_plus_independent_sensor")


ALERTS = [
    FiredAlert("a", "ITSSwitchDown", {}, "SW-06", "mai-dich", 0, 20),
    FiredAlert("b", "ITSCameraOffline", {}, "CAM-11", "mai-dich", 0, 30),
    FiredAlert("c", "ITSDeviceMetricCritical", {"metric": "data_age_seconds"}, SENSOR, "mai-dich", 30, 60),
]


def _pred(**overrides):
    base = dict(detected=True, detected_at=320.0,
                ranking_by_site={"mai-dich": ("CAM-11", "SW-06", SENSOR)}, symptoms=("CAM-11",), localized_at=330.0,
                findings=(Finding("SW-06", "network_link", "LinkDown"),
                          Finding(SENSOR, "device_hardware", "TelemetryMissing")), analysed_at=330.0)
    return TaskPrediction("x", **{**base, **overrides})


def test_two_root_case_scores_each_root_in_its_site(topology):
    ev = evaluate(_two_roots(), 300.0, ALERTS, topology, _pred())
    assert ev["detection"] == {"positive": True, "detected": True, "is_correct": True, "ttd_seconds": 20.0}
    loc = ev["localization"]
    assert loc["ranks"] == [2, 3] and loc["top1"] == 0 and loc["top3"] == 1.0
    assert loc["mrr"] == pytest.approx((1 / 2 + 1 / 3) / 2)
    assert loc["symptom_masking_rate"] == 1.0 and loc["ttl_seconds"] == 30.0
    assert ev["analysis"]["layer_accuracy"] == 1.0 and ev["analysis"]["fault_accuracy"] == 0.5
    assert ev["mitigation"]["success"] is False  # nothing executed


def test_work_order_success_requires_matching_type_and_target(topology):
    ok = _pred(mitigation=MitigationOutcome(actions=((WORK_ORDER, "mai-dich"),), verified_at=400.0, verified_healthy=False))
    assert evaluate(_two_roots(), 300.0, ALERTS, topology, ok)["mitigation"]["success"] is True
    wrong = _pred(mitigation=MitigationOutcome(actions=(("reboot_device", "CAM-11"),), verified_healthy=True,
                                               side_effect_nodes=("CAM-12",)))
    block = evaluate(_two_roots(), 300.0, ALERTS, topology, wrong)["mitigation"]
    assert block["success"] is False and block["side_effect"] is True


def test_negative_case_scores_detection_only(topology):
    ev = evaluate(quiet_case(), 300.0, [], topology, TaskPrediction("x", detected=False))
    assert ev["detection"]["is_correct"] is True
    assert ev["localization"] is None and ev["analysis"] is None and ev["mitigation"] is None


def test_summary_groups_by_system_and_difficulty(topology):
    def record(system, difficulty, case, pred):
        return {"system": system, "difficulty": difficulty, "family": case.family, "scenario_id": case.case_id,
                "status": "valid", "evaluation": evaluate(case, 300.0, ALERTS, topology, pred),
                "operations": {"turn_count": 2, "tool_calls_count": 4, "valid_action_ratio": 0.5}}
    records = [
        record("s", "hard", _two_roots(), _pred()),
        record("s", "easy", quiet_case(), TaskPrediction("s", detected=True)),
        {"system": "s", "difficulty": "easy", "status": "invalid", "scenario_id": "z"},
    ]
    summary = summarize(records, iters=200)
    overall = summary["s"]["overall"]
    assert overall["records"] == 2
    assert (overall["detection"]["tp"], overall["detection"]["fp"]) == (1, 1)
    assert overall["localization"]["top3"]["value"] == 1.0
    assert summary["s"]["by_difficulty"]["hard"]["localization"]["mrr"]["n"] == 1
    assert overall["operations"]["valid_action_ratio"] == 0.5


def test_bootstrap_and_paired_delta_are_deterministic():
    assert bootstrap_ci([], lambda xs: 1.0) == (None, None)
    lo, hi = bootstrap_ci([0.0, 1.0] * 20, lambda xs: sum(xs) / len(xs), iters=500, seed=1)
    assert 0.3 < lo < 0.5 < hi < 0.7
    assert (lo, hi) == bootstrap_ci([0.0, 1.0] * 20, lambda xs: sum(xs) / len(xs), iters=500, seed=1)
    assert bootstrap_ci([1], lambda xs: None, iters=10) == (None, None)
    delta = paired_delta({"a": 1.0, "b": 1.0}, {"a": 0.0, "b": 1.0}, iters=200)
    assert delta["delta"] == 0.5 and delta["n"] == 2
    assert delta == paired_delta({"b": 1.0, "a": 1.0}, {"b": 1.0, "a": 0.0}, iters=200)
    assert paired_delta({"a": 1.0}, {"b": 1.0}, iters=10) == {"delta": None, "n": 0, "ci95": [None, None]}


def test_all_task_times_use_earliest_fault_onset(topology):
    case = replace(_two_roots(), roots=tuple(replace(r, fault_start_s=r.fault_start_s + 15) for r in _two_roots().roots))
    prediction = _pred(mitigation=MitigationOutcome(actions=((WORK_ORDER, "SW-06"),), verified_at=400))
    ev = evaluate(case, 300, ALERTS, topology, prediction)
    assert ev["detection"]["ttd_seconds"] == 5
    assert ev["localization"]["ttl_seconds"] == 15
    assert ev["analysis"]["tta_seconds"] == 15
    assert ev["mitigation"]["ttm_seconds"] == 85


def test_wrong_site_root_and_missing_root_remain_in_denominator(topology):
    ev = evaluate(_two_roots(), 300, ALERTS, topology, _pred(ranking_by_site={"other": ("SW-06",)}))
    assert ev["localization"]["ranks"] == [None, None]
    assert ev["localization"]["top5"] == 0
    assert ev["localization"]["mrr"] == 0


def test_independent_downstream_root_is_excluded_from_masking(topology):
    ev = evaluate(_two_roots(), 300, ALERTS, topology, _pred(symptoms=(SENSOR,)))
    assert ev["localization"]["symptom_masking_rate"] == 0


def test_analysis_prefers_exact_findings_then_same_site_fallback(topology):
    pred = _pred(findings=(Finding("CAM-11", "network_link", "LinkDown"),
                           Finding("SW-06", "device_hardware", "StuckValue")))
    ev = evaluate(_two_roots(), 300, [], topology, pred)
    assert ev["analysis"]["predicted_layer"] == "device_hardware"
    assert ev["analysis"]["layer_accuracy"] == 0
    missing = _pred(findings=(Finding("unknown-node", "network_link", "LinkDown"),))
    ev = evaluate(_two_roots(), 300, [], topology, missing)
    assert ev["analysis"]["predicted_layer"] is None
    assert ev["analysis"]["fault_accuracy"] == 0


def test_missing_metrics_stay_null_and_positive_no_action_fails(topology):
    ev = evaluate(_two_roots(), 300, [], topology, TaskPrediction("s", detected=False))
    record = {"system": "s", "status": "valid", "scenario_id": "one", "difficulty": "hard", "family": "two", "evaluation": ev}
    overall = summarize([record], iters=50)["s"]["overall"]
    assert overall["detection"]["fn"] == 1
    assert overall["detection"]["ttd"]["mean"] is None
    assert overall["localization"]["symptom_masking_rate"] == {"value": None, "n": 0}
    assert overall["mitigation"]["success_rate"]["value"] == 0
    assert overall["mitigation"]["verified_healthy_rate"]["value"] is None
    assert overall["operations"]["est_cost_usd"] is None


@pytest.mark.parametrize("target", ["SW-06", "mai-dich", "cabinet"])
def test_work_order_accepts_root_cabinet_or_site(topology, target):
    if target == "cabinet":
        target = topology.cabinet_of("SW-06")
        assert target is not None
    pred = _pred(mitigation=MitigationOutcome(actions=((WORK_ORDER, target),)))
    assert evaluate(_two_roots(), 300, ALERTS, topology, pred)["mitigation"]["success"]


def test_remote_recovery_requires_executed_valid_action_and_verification(topology):
    case = replace(_two_roots(), mitigation=ExpectedMitigation("reset_poe_port", "CAM-11"))
    for outcome in (None, MitigationOutcome(verified_healthy=True),
                    MitigationOutcome(actions=(("reset_poe_port", "CAM-11"),), verified_healthy=None),
                    MitigationOutcome(actions=(("reset_poe_port", "CAM-11"),), verified_healthy=True, invalid=True)):
        assert not evaluate(case, 300, [], topology, _pred(mitigation=outcome))["mitigation"]["success"]
    pred = _pred(mitigation=MitigationOutcome(actions=(("reset_poe_port", "CAM-11"),), verified_healthy=True))
    assert evaluate(case, 300, [], topology, pred)["mitigation"]["success"]


def test_negative_action_harm_is_in_side_effect_denominator(topology):
    pred = TaskPrediction("s", detected=False, mitigation=MitigationOutcome(actions=(("reboot_device", "CAM-11"),), side_effect_nodes=("CAM-11",)))
    ev = evaluate(quiet_case(), 300, [], topology, pred)
    record = {"system": "s", "status": "valid", "scenario_id": "quiet", "difficulty": "easy", "family": "quiet", "evaluation": ev}
    overall = summarize([record], iters=50)["s"]["overall"]
    assert ev["localization"] is None and ev["analysis"] is None
    assert overall["mitigation"]["success_rate"]["n"] == 0
    assert overall["mitigation"]["side_effect_rate"]["value"] == 1


def test_paired_comparison_uses_only_shared_valid_case_ids(topology):
    def record(system, scenario, prediction, status="valid"):
        return {"system": system, "scenario_id": scenario, "status": status, "difficulty": "hard", "family": "two", "evaluation": evaluate(_two_roots(), 300, [], topology, prediction)}
    from aiops_its.benchmarks.its.models import BASELINE
    rows = [record(BASELINE, "a", _pred()), record("s", "a", _pred(ranking_by_site={"mai-dich": ("SW-06", SENSOR)})),
            record("s", "b", _pred()), record(BASELINE, "b", _pred(), "invalid")]
    delta = summarize(rows, iters=50)["s"]["vs_baseline"]["top1"]
    assert delta["n"] == 1 and delta["delta"] == 0.5


def test_summary_retains_cases_without_family(topology):
    ev = evaluate(quiet_case(), 300, [], topology, TaskPrediction("s", detected=False))
    rows = [{"system": "s", "scenario_id": "quiet", "status": "valid", "difficulty": "easy", "family": None, "evaluation": ev}]
    assert summarize(rows, iters=10)["s"]["by_family"][""]["records"] == 1

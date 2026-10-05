import pytest

from aiops_its.benchmarks.its.metrics import (
    aggregate,
    describe,
    false_root,
    hardware_pairs,
    incidents_ok,
    llm_cost_usd,
    noise_reduction,
    percentile,
    root_recall,
    topk,
)
from aiops_its.benchmarks.its.models import (
    AIOPS,
    BASELINE,
    RULE_BASED,
    BenchmarkCase,
    ExpectedRoot,
    LlmUsage,
    Remediation,
    RemediationOutcome,
    RunResult,
    SystemVerdict,
)


def case(case_id="c", roots=(("CB-01", "s1"),), category="power", source="named", **kwargs):
    return BenchmarkCase(
        case_id=case_id,
        title=case_id,
        source=source,
        category=category,
        difficulty="medium",
        steps=(),
        roots=tuple(ExpectedRoot(node, frozenset({"A"}), site) for node, site in roots),
        **kwargs,
    )


def verdict(system, notifications, ranking, *, incidents=1, symptoms=0, notified=None, detected=10.0):
    return SystemVerdict(
        system=system,
        notifications=notifications,
        notified_nodes=tuple(notified if notified is not None else [n for nodes in ranking.values() for n in nodes[:1]]),
        incidents=incidents,
        symptoms=symptoms,
        ranking=ranking,
        detected_at=detected,
    )


def run(c, verdicts, repeat=0, status="valid", **kwargs):
    return RunResult(case=c, mode="offline", repeat=repeat, status=status, verdicts={v.system: v for v in verdicts}, **kwargs)


def test_percentile_and_describe():
    assert percentile([], 50) is None
    assert percentile([1, 2, 3, 4], 50) == 2.5
    assert percentile([10], 95) == 10
    stats = describe([1.0, 2.0, 3.0])
    assert stats["n"] == 3 and stats["mean"] == 2.0 and stats["p50"] == 2.0 and stats["std"] == 1.0
    assert describe([])["mean"] is None


def test_topk_multi_root_scored_per_site():
    c = case(roots=(("CB-01", "s1"), ("CAM-09", "s2")))
    v = verdict(AIOPS, 2, {"s1": ("CB-01",), "s2": ("SW-05", "CAM-09")})
    assert topk(v, c, 1) == 0.5
    assert topk(v, c, 3) == 1.0
    assert topk(v, case(roots=()), 1) is None


def test_root_recall():
    c = case(roots=(("LTE-MD-01", "md"), ("CAM-11", "md")))
    assert root_recall(verdict(RULE_BASED, 1, {"md": ("LTE-MD-01", "CAM-11")}, notified=["LTE-MD-01"]), c) == 0.5


def test_incidents_ok():
    c = case(expect_incidents=1, symptoms_min=2)
    assert incidents_ok(verdict(AIOPS, 1, {}, incidents=1, symptoms=3), c) is True
    assert incidents_ok(verdict(BASELINE, 4, {}, incidents=4, symptoms=0), c) is False
    assert incidents_ok(verdict(AIOPS, 1, {}), case()) is None
    assert incidents_ok(verdict(AIOPS, 3, {}, incidents=2), case(max_incidents=1)) is False


def test_false_root():
    negative = case(roots=(("CAM-01", "s1"), ("CAM-02", "s1")), category="negative")
    assert false_root(verdict(AIOPS, 2, {"s1": ("CAM-01", "CAM-02")}), negative) is False
    assert false_root(verdict(RULE_BASED, 1, {"s1": ("CB-01", "CAM-01")}), negative) is True
    blip = case(roots=(), category="negative", expect_incidents=0)
    assert false_root(verdict(BASELINE, 1, {}, incidents=1), blip) is True
    assert false_root(verdict(AIOPS, 0, {}, incidents=0), blip) is False
    assert false_root(verdict(AIOPS, 1, {"s1": ("X",)}), case()) is None  # not a negative case


def test_noise_reduction_and_invalid_exclusion():
    c = case()
    runs = [
        run(c, [verdict(BASELINE, 4, {}), verdict(AIOPS, 1, {})]),
        run(c, [verdict(BASELINE, 6, {}), verdict(AIOPS, 1, {})]),
        run(c, [verdict(BASELINE, 100, {}), verdict(AIOPS, 100, {})], status="invalid", reason="timeout"),
    ]
    assert noise_reduction(runs, AIOPS)["value"] == pytest.approx(0.8)
    result = aggregate(runs, [BASELINE, AIOPS], {})
    assert result["overall"][AIOPS]["runs"] == 2
    assert result["invalid"] == [{"case_id": "c", "mode": "offline", "repeat": 0, "status": "invalid", "reason": "timeout"}]


def test_llm_cost():
    pricing = {"m": {"input": 0.30, "output": 2.50}}
    assert llm_cost_usd(LlmUsage("m", 1_000_000, 100_000, 1.0, 1), pricing) == pytest.approx(0.55)
    assert llm_cost_usd(LlmUsage("other", 10, 10), pricing) is None


def test_aggregate_scores_breakdown_and_operations():
    power = case("p", roots=(("CB-01", "s1"),), category="power", expect_incidents=1)
    negative = case(
        "n", roots=(("CAM-01", "s1"),), category="negative", remediation=Remediation("reset_poe_port", "CAM-01")
    )
    remediated = RemediationOutcome("reset_poe_port", "CAM-01", True, approved_at=100.0, verified_at=110.0,
                                    recovered=True, verdict_correct=True)
    runs = [
        run(power, [verdict(BASELINE, 3, {"s1": ("SW-01", "CB-01")}, incidents=3), verdict(AIOPS, 1, {"s1": ("CB-01",)})], repeat=0),
        run(power, [verdict(BASELINE, 3, {"s1": ("CB-01",)}, incidents=3), verdict(AIOPS, 1, {"s1": ("CB-01",)})], repeat=1),
        run(negative, [verdict(BASELINE, 1, {"s1": ("CAM-01",)}), verdict(AIOPS, 1, {"s1": ("CAM-01",)})],
            remediation=remediated, llm=LlmUsage("m", 1000, 200, 4.0, 2)),
    ]
    result = aggregate(runs, [BASELINE, AIOPS], {"m": {"input": 1.0, "output": 1.0}})
    overall = result["overall"]
    assert overall[AIOPS]["top1"]["value"] == 1.0
    assert overall[BASELINE]["top1"]["value"] == pytest.approx(2 / 3)
    assert overall[BASELINE]["incident_accuracy"]["value"] == 0.0
    assert overall[AIOPS]["false_root_rate"]["value"] == 0.0
    assert overall[AIOPS]["mttd"]["mean"] == 10.0
    assert set(result["by_category"]) == {"power", "negative"}
    assert result["by_category"]["power"][AIOPS]["cases"] == 1
    ops = result["operations"]
    assert ops["mttr"]["mean"] == 10.0 and ops["recovery_rate"]["value"] == 1.0
    assert ops["verification_accuracy"]["value"] == 1.0
    assert ops["tokens_in"] == 1000 and ops["usd_per_rca"] == pytest.approx(0.0012)


def test_hardware_pairs():
    hw = case("hw/rtsp_hang", roots=(("CAM-LAB-02", "lab-vdt"),), source="hardware")
    twin = case("twin/rtsp_hang", roots=(("CAM-LAB-02", "lab-vdt"),), source="twin", twin_of="rtsp_hang")
    runs = [
        run(hw, [verdict(AIOPS, 1, {"lab-vdt": ("CAM-LAB-02",)}, detected=40.0)]),
        run(twin, [verdict(AIOPS, 1, {"lab-vdt": ("CAM-LAB-02",)}, detected=35.0)]),
    ]
    (pair,) = hardware_pairs(runs)
    assert pair["case"] == "rtsp_hang"
    assert pair["real"]["top1"] == 1.0 and pair["twin"]["mttd"] == 35.0

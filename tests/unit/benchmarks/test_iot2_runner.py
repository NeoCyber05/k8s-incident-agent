from dataclasses import replace

import pytest

from aiops_its.benchmarks.its.agents import ScriptedTopologyAgent
from aiops_its.benchmarks.its.catalog import load_benchmark_config
from aiops_its.benchmarks.its.models import AIOPS, BASELINE, RULE_BASED
from aiops_its.benchmarks.its.task_runner import IotTaskRunner, streaming_prediction
from aiops_its.its.topology import default_topology_path, load_topology
from tests.unit.benchmarks.iot2_fixtures import camera_hang_case, quiet_case


@pytest.fixture(scope="module")
def topology():
    return load_topology(default_topology_path(), profile="small")


def _runner(topology, **kwargs):
    config = replace(load_benchmark_config(), warmup_seconds=30)
    return IotTaskRunner(config, topology, run_id="t", **kwargs)


async def test_streaming_systems_and_agent_produce_spec_records(topology):
    records = await _runner(topology, agents=[ScriptedTopologyAgent()]).run_case(camera_hang_case(topology))
    assert [r["system"] for r in records] == [BASELINE, RULE_BASED, AIOPS, "agent_scripted"]
    for record in records:
        assert record["status"] == "valid" and record["run_id"] == "t"
        assert set(record["evaluation"]) == {"detection", "localization", "analysis", "mitigation"}
        assert set(record["operations"]) >= {"turn_count", "tool_calls_count", "valid_action_ratio",
                                             "tokens_in", "tokens_out", "est_cost_usd"}
        assert record["evaluation"]["detection"]["is_correct"]
    baseline = records[0]["evaluation"]
    assert baseline["localization"]["top1"] == 1.0
    assert baseline["mitigation"]["action_executed"] == "reset_poe_port"
    assert baseline["mitigation"]["success"] is True
    assert "trajectory" in records[-1]


async def test_quiet_case_gets_no_mitigation(topology):
    records = await _runner(topology).run_case(quiet_case())
    assert all(r["evaluation"]["mitigation"] is None and r["evaluation"]["detection"]["is_correct"] for r in records)


async def test_agent_failure_is_invalid_not_wrong(topology):
    class Broken:
        name, model = "agent_broken", None

        async def run(self, env):
            raise RuntimeError("gateway 502")

    records = await _runner(topology, systems=(), agents=[Broken()]).run_case(camera_hang_case(topology))
    assert records == [{"run_id": "t", "scenario_id": "iot2/test/cam", "system": "agent_broken", "repeat": 0,
                        "status": "invalid", "reason": "agent: gateway 502", "difficulty": "medium",
                        "family": "rtsp_hang_ping_ok"}]


def test_findings_use_each_sites_first_decision_and_freeze_rankings():
    from aiops_its.benchmarks.its.models import FiredAlert, RunResult, SystemVerdict

    case = quiet_case()
    alerts = [FiredAlert("a", "ITSCameraOffline", {"meaning": "poe_hang"}, "A", "S1", 0, 10),
              FiredAlert("b", "ITSCameraOffline", {"meaning": "poe_hang"}, "B", "S2", 0, 80),
              FiredAlert("late", "ITSUplinkDown", {}, "C", "S1", 0, 100)]
    verdict = SystemVerdict(BASELINE, 3, ("A", "B", "C"), 2, 0,
                            {"S1": ("C", "A"), "S2": ("B",)}, 10)
    run = RunResult(case, "offline", 0, alerts=alerts, verdicts={BASELINE: verdict},
                    initial_rankings={BASELINE: {"S1": ("A",), "S2": ("B",)}},
                    decision_at={BASELINE: {"S1": 40, "S2": 90}})
    pred = streaming_prediction(run, BASELINE)
    assert pred.ranking_by_site == {"S1": ("A",), "S2": ("B",)}
    assert [f.node for f in pred.findings] == ["A", "B"]
    run.initial_rankings[BASELINE]["S1"] = ("C",)
    assert pred.ranking_by_site["S1"] == ("A",)


async def test_agent_isolation_repeat_seed_and_judge_failure(topology):
    seeds = []
    seen = []

    class ProbeAgent:
        name, model = "agent_probe", "priced"

        async def run(self, env):
            seeds.append(env.run.runner.catalog[env.case.case_id].seed)
            env.start()
            seen.append(env.call("check_device_connectivity", {"node_id": "CAM-02"})["up"])
            env.prediction.reasoning = "observed down"
            env.prediction.operations.tokens_in = 1000
            env.prediction.operations.tokens_out = 2000
            env.prediction.detected = True
            env.run.simulator.reset_poe_port("CAM-02", downtime_s=0)

    class BrokenJudge:
        async def score(self, *args):
            raise RuntimeError("judge offline")

    runner = _runner(topology, systems=(), agents=[ProbeAgent(), ProbeAgent()], judge=BrokenJudge(),
                     pricing={"priced": {"input": 2, "output": 3}})
    records = await runner.run_case(camera_hang_case(topology), repeat=2)
    assert seen == [0, 0]
    assert seeds == [11 + 2 * 7919] * 2
    assert all(r["status"] == "valid" and r["judge_error"] == "judge offline" for r in records)
    assert all(r["operations"]["est_cost_usd"] == pytest.approx(0.008) for r in records)


async def test_driver_and_replay_infrastructure_failures_are_invalid(topology, monkeypatch):
    runner = _runner(topology)

    async def broken(*args):
        raise RuntimeError("simulation unavailable")

    monkeypatch.setattr(runner.driver, "run_case", broken)
    records = await runner.run_case(camera_hang_case(topology))
    assert len(records) == 3
    assert all(r["status"] == "invalid" and "evaluation" not in r for r in records)

    runner = _runner(topology)
    monkeypatch.setattr("aiops_its.benchmarks.its.task_runner.replay_mitigation", broken)
    records = await runner.run_case(camera_hang_case(topology))
    assert all(r["status"] == "invalid" for r in records)


async def test_mitigation_never_uses_future_alert_or_ground_truth(topology, monkeypatch):
    from aiops_its.benchmarks.its.models import FiredAlert, RunResult, TaskPrediction
    from aiops_its.benchmarks.its.taxonomy import WORK_ORDER

    case = camera_hang_case(topology)
    site = topology.site_of("CAM-02")
    run = RunResult(case, "offline", 0,
                    alerts=[FiredAlert("late", "ITSCameraOffline", {"meaning": "poe_hang"},
                                       "CAM-02", site, 100, 100)],
                    decision_at={BASELINE: {site: 50}})
    prediction = TaskPrediction(BASELINE, ranking_by_site={site: ("CAM-02",)})

    async def capture(*args, **kwargs):
        assert kwargs["seed"] == 11 and kwargs["decision_at"] == 50
        assert await kwargs["choose"](None) == (WORK_ORDER, "CAM-02")

    monkeypatch.setattr("aiops_its.benchmarks.its.task_runner.replay_mitigation", capture)
    await _runner(topology)._streaming_mitigation(case, run, BASELINE, prediction, 11)


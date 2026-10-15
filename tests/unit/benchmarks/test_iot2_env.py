import pytest

from aiops_its.benchmarks.its.env import EnvSettings, IotEnvironment
from aiops_its.benchmarks.its.rules import load_rule_specs
from aiops_its.benchmarks.its.task_eval import evaluate
from aiops_its.its.topology import default_topology_path, load_topology
from tests.unit.benchmarks.iot2_fixtures import CAM, camera_hang_case, quiet_case

from aiops_its.benchmarks.its.env import MAX_POINTS
from aiops_its.benchmarks.its.models import TelemetryGap
from dataclasses import replace


@pytest.fixture(scope="module")
def topology():
    return load_topology(default_topology_path(), profile="small")


def make_env(topology, case, **settings):
    return IotEnvironment(case, topology, load_rule_specs(), step_seconds=5, warmup_seconds=30, seed=case.seed,
                          system="agent_test", settings=EnvSettings(**settings))


def test_full_session_scores_a_correct_poe_reset(topology):
    case = camera_hang_case(topology)
    env = make_env(topology, case)
    assert "detection" in env.start()
    assert any(a["node_id"] == CAM for a in env.call("list_active_alarms")["alarms"])
    probe = env.call("check_device_connectivity", {"node_id": CAM})
    assert probe["up"] == 0 and probe["ping"] == 1  # stream dead, host still answers
    env.call("submit_solution", {"task_name": "detection", "payload": {"has_anomaly": True}})
    env.call("submit_solution", {"task_name": "localization", "payload": {"ranking": [CAM]}})
    env.call("submit_solution", {"task_name": "analysis", "payload": {
        "findings": [{"node_id": CAM, "layer": "device_hardware", "fault_type": "HardwareFreeze"}],
        "reasoning_summary": "ping ok, stream down: PoE hang"}})
    assert env.call("execute_device_action", {"action_name": "reset_poe_port", "target_id": CAM})["status"] == "executed"
    action_at = env.now - 5
    assert env.call("check_device_connectivity", {"node_id": CAM})["up"] == 0
    verify_started_at = env.now
    env.call("submit_solution", {"task_name": "mitigation", "payload": {}})
    assert env.done
    assert env.prediction.mitigation.executed_at == action_at
    assert env.prediction.mitigation.verified_at == verify_started_at + 120
    ev = evaluate(case, env.run.fault_at, env.run.evaluator.alerts(), topology, env.prediction)
    assert ev["detection"]["is_correct"] and ev["localization"]["top1"] == 1.0
    assert ev["analysis"]["layer_correct"] and ev["mitigation"]["success"] is True
    assert env.prediction.operations.valid_action_ratio == 1.0


def test_out_of_order_unknown_and_malformed_calls_are_invalid(topology):
    env = make_env(topology, camera_hang_case(topology))
    env.start()
    assert "error" in env.call("execute_device_action", {"action_name": "reboot_device", "target_id": CAM})
    assert "error" in env.call("submit_solution", {"task_name": "analysis", "payload": {}})
    assert "error" in env.call("teleport", {})
    assert "error" in env.call("query_topology", {"node_id": "NOPE"})
    assert "error" in env.call_json("list_active_alarms", "{not json")
    ops = env.prediction.operations
    assert (ops.tool_calls, ops.valid_tool_calls) == (5, 0)


def test_no_anomaly_declaration_ends_the_session(topology):
    env = make_env(topology, quiet_case())
    env.start()
    env.call("submit_solution", {"task_name": "detection", "payload": {"has_anomaly": False}})
    assert env.done and env.prediction.detected is False


def test_tool_calls_cost_simulated_time_and_budget(topology):
    env = make_env(topology, quiet_case(), max_tool_calls=3)
    env.start()
    t0 = env.now
    for _ in range(3):
        env.call("list_active_alarms")
    assert env.now == pytest.approx(t0 + 15)
    assert env.done and env.end_reason == "tool budget exhausted"


def test_telemetry_series_is_relative_and_observed(topology):
    env = make_env(topology, camera_hang_case(topology))
    env.start()
    assert "its_device_up" in env.call("get_telemetry_series", {"node_id": CAM, "metric_name": "*"})["available"]
    series = env.call("get_telemetry_series", {"node_id": CAM, "metric_name": "its_device_up",
                                               "start_time": -120, "end_time": 0})["series"]["its_device_up"]
    assert series[-1][1] == 0 and all(t <= 0 for t, _ in series)
    topo = env.call("query_topology", {"node_id": CAM})
    assert topo["ancestors"][0] == topology.node(CAM).parents[0]


@pytest.mark.parametrize("raw", ["{broken", "[]", "null", "42", '"text"'])
def test_invalid_json_arguments_consume_time_and_exhaust_budget(topology, raw):
    env = make_env(topology, quiet_case(), max_tool_calls=1)
    env.start()
    before = env.now
    assert "error" in env.call_json("list_active_alarms", raw)
    assert env.now == before + 5
    assert env.done and env.end_reason == "tool budget exhausted"
    assert (env.prediction.operations.tool_calls, env.prediction.operations.valid_tool_calls) == (1, 0)
    assert len(env.trajectory) == 1
    assert "error" in env.call("list_active_alarms")
    assert env.now == before + 5 and len(env.trajectory) == 1


def test_non_mapping_direct_arguments_are_accounted(topology):
    env = make_env(topology, quiet_case(), max_tool_calls=2)
    env.start()
    before = env.now
    assert "error" in env.call("query_topology", [])
    assert "error" in env.call("missing", {})
    assert env.now == before + 10 and env.done
    assert env.prediction.operations.valid_action_ratio == 0


@pytest.mark.parametrize("payload", [{"has_anomaly": "true"}, {"has_anomaly": 1},
                                     {"has_anomaly": True, "extra": 1}, []])
def test_submission_payloads_are_strict_and_do_not_advance_task(topology, payload):
    env = make_env(topology, quiet_case())
    env.start()
    assert "error" in env.call("submit_solution", {"task_name": "detection", "payload": payload})
    assert env.submitted == [] and env.prediction.detected is None


def test_start_is_fixed_and_idempotent(topology):
    env = make_env(topology, quiet_case())
    env.start()
    assert env.now == env.run.fault_at + 60
    env.call("list_active_alarms")
    before = env.now
    env.start()
    assert env.now == before


def test_history_is_bounded_keeps_latest_and_preserves_null(topology, monkeypatch):
    env = make_env(topology, quiet_case())
    env.start()
    now = env.now
    points = [(now - 200 + index, None if index == 200 else float(index)) for index in range(201)]
    monkeypatch.setattr(env.run.store, "history", lambda *args: {"its_device_up": points})
    result = env.call("get_telemetry_series", {"node_id": CAM, "metric_name": "its_device_up"})
    series = result["series"]["its_device_up"]
    assert len(series) <= MAX_POINTS and series[0] == (-200, 0)
    assert series[-1] == (0, None)


def test_probe_observes_missing_telemetry_without_truth_fallback(topology):
    case = replace(camera_hang_case(topology), telemetry_gaps=(
        TelemetryGap(CAM, 0, 300, metric="its_device_up", label="device_id"),))
    env = make_env(topology, case)
    env.start()
    probe = env.call("check_device_connectivity", {"node_id": CAM})
    assert probe["up"] is None and probe["ping"] == 1


@pytest.mark.parametrize("settings", [{"max_tool_calls": 0}, {"max_tool_calls": True},
    {"tool_cost_s": -1}, {"verify_window_s": float("nan")}, {"session_start_s": float("inf")}])
def test_invalid_settings_fail_fast(settings):
    with pytest.raises(ValueError):
        EnvSettings(**settings)


@pytest.mark.parametrize("arguments", [{"node_id": CAM, "start_time": float("nan")},
    {"node_id": CAM, "metric_name": "its_device_up", "end_time": 1},
    {"node_id": CAM, "depth": 1.5}, {"node_id": CAM, "depth": True}])
def test_invalid_investigation_arguments_return_errors(topology, arguments):
    env = make_env(topology, quiet_case())
    env.start()
    tool = "query_topology" if "depth" in arguments else "get_telemetry_series"
    assert "error" in env.call(tool, arguments)
    assert env.prediction.operations.valid_tool_calls == 0


def test_topology_tools_do_not_expose_simulator_metric_ranges(topology):
    env = make_env(topology, quiet_case())
    env.start()
    public = env.call("query_topology", {"node_id": CAM})["node"]
    for metric in public.get("type", {}).get("metrics", []):
        assert "sim" not in metric

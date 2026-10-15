import json
from copy import deepcopy
from types import SimpleNamespace

import pytest

from aiops_its.benchmarks.its.agents import AgentProtocol, LlmReactAgent, ScriptedTopologyAgent, SYSTEM_PROMPT, TOOL_SCHEMAS
from aiops_its.benchmarks.its.taxonomy import FAULT_TYPES, LAYERS
from aiops_its.benchmarks.its.env import EnvSettings, IotEnvironment
from aiops_its.benchmarks.its.rules import load_rule_specs
from aiops_its.benchmarks.its.task_eval import evaluate
from aiops_its.its.topology import default_topology_path, load_topology
from tests.unit.benchmarks.iot2_fixtures import CAM, camera_hang_case, quiet_case


@pytest.fixture(scope="module")
def topology():
    return load_topology(default_topology_path(), profile="small")


def make_env(topology, case, system="agent"):
    return IotEnvironment(case, topology, load_rule_specs(), step_seconds=5, warmup_seconds=30, seed=case.seed,
                          system=system, settings=EnvSettings())


def _resp(calls=(), content="", tokens_in=100, tokens_out=20):
    tool_calls = [SimpleNamespace(id=f"c{i}", function=SimpleNamespace(
        name=name, arguments=args if isinstance(args, str) else json.dumps(args))) for i, (name, args) in enumerate(calls)]
    message = SimpleNamespace(content=content, tool_calls=tool_calls or None)
    return SimpleNamespace(choices=[SimpleNamespace(message=message)],
                           usage=SimpleNamespace(prompt_tokens=tokens_in, completion_tokens=tokens_out))


def test_tool_schemas_cover_the_spec_action_space():
    assert {t["function"]["name"] for t in TOOL_SCHEMAS} == {
        "query_topology", "get_telemetry_series", "check_device_connectivity", "list_active_alarms",
        "execute_device_action", "submit_solution"}


async def test_scripted_agent_solves_a_single_device_case(topology):
    case = camera_hang_case(topology)
    env = make_env(topology, case, "agent_scripted")
    await ScriptedTopologyAgent().run(env)
    ev = evaluate(case, env.run.fault_at, env.run.evaluator.alerts(), topology, env.prediction)
    assert env.done and ev["localization"]["top1"] == 1.0 and ev["mitigation"]["success"] is True


async def test_scripted_agent_declares_quiet_cases_healthy(topology):
    env = make_env(topology, quiet_case(), "agent_scripted")
    await ScriptedTopologyAgent().run(env)
    assert env.done and env.prediction.detected is False


async def test_llm_agent_drives_env_and_accounts_usage(topology):
    analysis = {"findings": [{"node_id": CAM, "layer": "device_hardware", "fault_type": "HardwareFreeze"}],
                "reasoning_summary": "ping ok, stream down"}
    script = iter([
        _resp([("list_active_alarms", {})]),
        _resp([("submit_solution", {"task_name": "detection", "payload": {"has_anomaly": True}})]),
        _resp([("check_device_connectivity", "{broken")]),
        _resp(content="thinking"),
        _resp([("submit_solution", {"task_name": "localization", "payload": {"ranking": [CAM]}}),
               ("submit_solution", {"task_name": "analysis", "payload": analysis})]),
        _resp([("execute_device_action", {"action_name": "reset_poe_port", "target_id": CAM})]),
        _resp([("submit_solution", {"task_name": "mitigation", "payload": {}})]),
    ])
    seen = []

    async def fake_completion(**kwargs):
        seen.append(deepcopy(kwargs))
        return next(script)

    env = make_env(topology, camera_hang_case(topology))
    await LlmReactAgent("fake/model", completion=fake_completion, max_turns=10).run(env)
    ops = env.prediction.operations
    assert env.done and ops.turns == 7
    assert (ops.tokens_in, ops.tokens_out) == (700, 140)
    assert (ops.tool_calls, ops.valid_tool_calls) == (7, 6)
    assert seen[0]["model"] == "fake/model" and seen[0]["tools"] == TOOL_SCHEMAS
    assert env.prediction.mitigation.verified_healthy is True
    assert ops.wall_s >= 0
    assert seen[4]["messages"][-1]["content"] == "Call a tool or submit the next task."
    assistant = seen[2]["messages"][-2]
    result = seen[2]["messages"][-1]
    assert result["role"] == "tool" and result["tool_call_id"] == assistant["tool_calls"][0]["id"]


def test_prompt_describes_all_tasks_layers_and_faults():
    assert AgentProtocol is not None
    for value in (*LAYERS, *FAULT_TYPES, "detection", "localization", "analysis", "mitigation"):
        assert value in SYSTEM_PROMPT
    for schema in TOOL_SCHEMAS:
        assert schema["type"] == "function"
        assert schema["function"]["parameters"]["type"] == "object"


async def test_llm_unknown_tools_and_empty_text_exhaust_turn_budget(topology):
    script = iter([_resp(content=""), _resp([("unknown_tool", {})])])
    seen = []

    async def fake_completion(**kwargs):
        seen.append(deepcopy(kwargs))
        return next(script)

    env = make_env(topology, quiet_case())
    await LlmReactAgent("fake/model", completion=fake_completion, max_turns=2).run(env)
    assert env.done and env.end_reason == "turn budget exhausted"
    assert env.prediction.operations.turns == 2
    assert env.prediction.operations.tool_calls == 1
    assert env.prediction.operations.valid_tool_calls == 0
    assert seen[1]["messages"][-1]["content"] == "Call a tool or submit the next task."


async def test_llm_quiet_submission_stops_without_extra_completion(topology):
    async def fake_completion(**kwargs):
        return _resp([("submit_solution", {"task_name": "detection", "payload": {"has_anomaly": False}})])

    env = make_env(topology, quiet_case())
    await LlmReactAgent("fake/model", completion=fake_completion).run(env)
    assert env.done and env.prediction.detected is False
    assert env.prediction.operations.turns == 1


@pytest.mark.parametrize("limit", [1, 2, 3, 4, 5])
async def test_scripted_agent_handles_early_tool_budget(topology, limit):
    case = camera_hang_case(topology)
    env = IotEnvironment(case, topology, load_rule_specs(), step_seconds=5, warmup_seconds=30,
                         seed=case.seed, system="agent_scripted", settings=EnvSettings(max_tool_calls=limit))
    await ScriptedTopologyAgent().run(env)
    assert env.done and env.prediction.operations.tool_calls == limit


@pytest.mark.parametrize("alarms", [[{}], [{"node_id": "not-a-node", "name": "unknown"}]])
async def test_scripted_unresolvable_alarms_finish_without_inventing_node(topology, monkeypatch, alarms):
    env = make_env(topology, quiet_case())
    monkeypatch.setitem(env._tools, "list_active_alarms", lambda: {"alarms": alarms})
    await ScriptedTopologyAgent().run(env)
    assert env.done and env.prediction.detected is True
    assert env.prediction.ranking_by_site == {}


async def test_scripted_promotes_three_alarmed_siblings(topology, monkeypatch):
    switch = next(s for s in topology.nodes("switch")
                  if sum(topology.node(k).kind == "device" for k in topology.children(s.id)) >= 3)
    kids = [k for k in topology.children(switch.id) if topology.node(k).kind == "device"][:3]
    alarms = [{"node_id": k, "name": "ITSCameraFrameDrop", "fired_s_ago": 20} for k in kids]
    env = make_env(topology, quiet_case())
    monkeypatch.setitem(env._tools, "list_active_alarms", lambda: {"alarms": alarms})
    await ScriptedTopologyAgent().run(env)
    assert env.done
    assert env.prediction.ranking_by_site[switch.site_id][0] == switch.id
    assert set(env.prediction.symptoms) == set(kids)
    assert env.prediction.findings[0].fault_type == "PortFlapping"


async def test_scripted_unknown_alarm_name_uses_field_work_order(topology, monkeypatch):
    env = make_env(topology, quiet_case())
    monkeypatch.setitem(env._tools, "list_active_alarms", lambda: {
        "alarms": [{"node_id": CAM, "name": "unknown"}]})
    await ScriptedTopologyAgent().run(env)
    assert env.done
    actions = [item for item in env.trajectory if item["tool"] == "execute_device_action"]
    assert actions[0]["args"] == {"action_name": "create_field_work_order", "target_id": CAM}

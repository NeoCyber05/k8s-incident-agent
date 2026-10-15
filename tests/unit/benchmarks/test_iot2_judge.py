"""Judge tests use injected completions; no provider requests are made."""

import json
from types import SimpleNamespace

import pytest

from aiops_its.benchmarks.its.judge import CRITERIA, MAX_TRAJECTORY_CHARS, LlmJudge
from aiops_its.benchmarks.its.models import Finding, TaskPrediction
from aiops_its.its.topology import default_topology_path, load_topology
from tests.unit.benchmarks.iot2_fixtures import CAM, camera_hang_case


def _reply(text):
    async def completion(**kwargs):
        completion.kwargs = kwargs
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=text))])
    return completion


def _inputs():
    case = camera_hang_case(load_topology(default_topology_path(), profile="small"))
    prediction = TaskPrediction(
        "a", findings=(Finding(CAM, "device_hardware", "HardwareFreeze"),), reasoning="ping ok",
    )
    return case, prediction, [{"t": 60, "tool": "list_active_alarms", "args": {}, "result": "{}"}]


async def test_judge_averages_six_criteria_and_sees_ground_truth():
    scores = {criterion: 8 for criterion in CRITERIA} | {"hallucination_check": 2}
    completion = _reply("Here: " + json.dumps({"scores": scores, "rationale": "ok"}))
    result = await LlmJudge("judge/model", completion=completion).score(*_inputs())
    assert result.overall == (8 * 5 + 2) / 6
    assert result.model == "judge/model"
    assert result.rationale == "ok"
    prompt = completion.kwargs["messages"][0]["content"]
    assert "HardwareFreeze" in prompt and "list_active_alarms" in prompt
    assert "reset_poe_port" in prompt and "rtsp_hang_ping_ok" in prompt
    assert completion.kwargs["model"] == "judge/model"
    assert completion.kwargs["temperature"] == 0.0


@pytest.mark.parametrize("text", [
    "no json", None, "{broken}",
    json.dumps({"scores": {"task_completion": 9}, "rationale": ""}),
    json.dumps({"scores": {criterion: "bad" for criterion in (
        "task_completion", "data_retrieval_accuracy", "result_verification",
        "agent_sequence", "clarity_justification", "hallucination_check",
    )}}),
    json.dumps({"scores": None}),
])
async def test_judge_returns_none_on_malformed_or_partial_output(text):
    assert await LlmJudge("j", completion=_reply(text)).score(*_inputs()) is None


async def test_scores_are_clamped_to_one_to_ten():
    scores = {criterion: 15 for criterion in CRITERIA} | {"agent_sequence": -3}
    result = await LlmJudge("j", completion=_reply(json.dumps({"scores": scores}))).score(*_inputs())
    assert result.scores["task_completion"] == 10
    assert result.scores["agent_sequence"] == 1
    assert result.overall == (10 * 5 + 1) / 6


async def test_trajectory_is_bounded_without_truncating_findings_or_reasoning():
    case, prediction, _ = _inputs()
    completion = _reply(json.dumps({"scores": {criterion: 8 for criterion in CRITERIA}}))
    trajectory = [{"result": "x" * (MAX_TRAJECTORY_CHARS * 2)}]
    await LlmJudge("j", completion=completion).score(case, prediction, trajectory)
    prompt = completion.kwargs["messages"][0]["content"]
    actual = prompt.split("Agent tool trajectory (t = seconds after fault onset): ", 1)[1]
    actual = actual.split("\nAgent findings:", 1)[0]
    assert len(actual) == MAX_TRAJECTORY_CHARS
    assert actual == json.dumps(trajectory)[:MAX_TRAJECTORY_CHARS]
    assert "Agent reasoning: ping ok" in prompt


async def test_missing_completion_message_returns_none():
    async def completion(**kwargs):
        return SimpleNamespace(choices=[])
    assert await LlmJudge("j", completion=completion).score(*_inputs()) is None

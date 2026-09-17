import pytest

from aiops_its.agent.benchmark.decision import LiteLlmBenchmarkDecision
from aiops_its.agent.benchmark.protocol import BenchmarkProtocolError


@pytest.mark.asyncio
async def test_decision_returns_fenced_action_text():
    async def complete(messages, **kwargs):
        return "Thought: logs first\n```\nget_logs('geo', 'test-hotel-reservation')\n```"

    fn = LiteLlmBenchmarkDecision(complete=complete)
    result = await fn(
        "Please take the next action",
        {
            "problem_desc": "detect anomalies",
            "instructions": "one fenced action",
            "available_actions": {
                "get_logs": {"description": "logs"},
                "submit": {"description": "submit"},
            },
            "history": [],
            "task_family": "detection",
        },
    )
    assert "get_logs(" in result


@pytest.mark.asyncio
async def test_decision_retries_once_on_unparseable_output():
    calls = {"n": 0}

    async def complete(messages, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            return "I think there is an anomaly."
        return "```\nsubmit('Yes')\n```"

    fn = LiteLlmBenchmarkDecision(complete=complete)
    result = await fn(
        "observe",
        {
            "available_actions": {"submit": {}},
            "history": [],
            "task_family": "detection",
        },
    )
    assert "submit('Yes')" in result
    assert calls["n"] == 2


@pytest.mark.asyncio
async def test_decision_raises_when_retry_still_unparseable():
    async def complete(messages, **kwargs):
        return "still not an action"

    fn = LiteLlmBenchmarkDecision(complete=complete)
    with pytest.raises(BenchmarkProtocolError):
        await fn(
            "observe",
            {
                "available_actions": {"submit": {}},
                "history": [],
                "task_family": "detection",
            },
        )


def test_system_prompt_lists_only_advertised_actions_and_forbids_ground_truth():
    prompt = LiteLlmBenchmarkDecision.build_system_prompt(
        {
            "problem_desc": "Hotel Reservation",
            "instructions": "submit Yes or No",
            "available_actions": {
                "get_logs": {"description": "logs"},
                "submit": {"description": "submit"},
            },
            "task_family": "detection",
            "namespace": "test-hotel-reservation",
            "advertised_components": ["geo", "frontend"],
            "allow_write": False,
        }
    )
    assert "get_logs" in prompt and "submit" in prompt
    assert "exec_shell" not in prompt
    assert "expected" not in prompt.lower()
    assert "geo" in prompt
    assert "frontend" in prompt

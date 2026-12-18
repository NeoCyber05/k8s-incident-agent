import pytest

from k8s_incident_agent.agent.benchmark.decision import LiteLlmBenchmarkDecision
from k8s_incident_agent.agent.benchmark.protocol import BenchmarkProtocolError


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


def test_system_prompt_for_mitigation_includes_instructions_and_playbook():
    prompt = LiteLlmBenchmarkDecision.build_system_prompt(
        {
            "problem_desc": "Hotel Reservation Mitigation",
            "instructions": "submit() when done",
            "available_actions": {
                "exec_shell": {"description": "shell command"},
                "submit": {"description": "submit"},
            },
            "task_family": "mitigation",
            "namespace": "test-hotel-reservation",
            "advertised_components": ["geo"],
            "allow_write": True,
        }
    )
    assert "Mitigation instructions:" in prompt
    assert "exec_shell" in prompt
    assert "submit()" in prompt


def test_stub_decision_supports_mitigation():
    from k8s_incident_agent.agent.benchmark.runner import stub_decision

    action_step0 = stub_decision(
        "observe",
        {"task_family": "mitigation", "step": 0, "namespace": "test-hotel-reservation"},
    )
    assert action_step0.name == "exec_shell"
    assert "test-hotel-reservation" in action_step0.args[0]

    action_step1 = stub_decision(
        "observe",
        {"task_family": "mitigation", "step": 1, "namespace": "test-hotel-reservation"},
    )
    assert "submit()" in action_step1

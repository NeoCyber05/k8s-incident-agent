import json

import pytest

from k8s_incident_agent.agent.benchmark import AiopsItsBenchmarkAgent, BenchmarkAction, BenchmarkProtocolError


@pytest.mark.asyncio
async def test_init_context_is_visible_on_first_get_action():
    seen = {}

    async def decision(observation, state):
        seen["observation"] = observation
        seen["problem_desc"] = state.get("problem_desc")
        seen["instructions"] = state.get("instructions")
        return BenchmarkAction("submit", args=("Yes",))

    agent = AiopsItsBenchmarkAgent(decision, {"submit": {}}, task_family="detection")
    agent.init_context("detect anomalies in hotel reservation", "submit Yes or No", {"submit": "doc"})
    await agent.get_action("Please take the next action")
    assert "hotel reservation" in seen["problem_desc"]
    assert "Yes or No" in seen["instructions"]


def test_init_context_does_not_include_expected_root_cause():
    agent = AiopsItsBenchmarkAgent(
        lambda *_: BenchmarkAction("submit", args=("Yes",)),
        {"submit": {}},
    )
    agent.init_context("desc", "instructions", {"submit": "doc"})
    dumped = json.dumps(agent.session.__dict__, default=str)
    assert "expected_root_cause" not in dumped
    assert "Misconfigured MongoDB" not in dumped


def test_init_context_rejects_blank_problem_desc():
    agent = AiopsItsBenchmarkAgent(
        lambda *_: BenchmarkAction("submit", args=("Yes",)),
        {"submit": {}},
    )
    with pytest.raises(BenchmarkProtocolError, match="problem_desc"):
        agent.init_context("  ", "instructions", {"submit": "doc"})


@pytest.mark.asyncio
async def test_init_context_rebinds_advertised_actions():
    async def decision(observation, state):
        assert "get_logs" in state["available_actions"]
        return BenchmarkAction("get_logs", args=("geo", "test-hotel-reservation"))

    agent = AiopsItsBenchmarkAgent(decision, {"submit": {}}, task_family="detection")
    agent.init_context(
        "detect anomalies",
        "use advertised APIs",
        {
            "get_logs": "Collect logs",
            "submit": "Submit Yes or No",
        },
    )
    rendered = await agent.get_action("Please take the next action")
    assert "get_logs(" in rendered

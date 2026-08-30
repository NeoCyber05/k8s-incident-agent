import pytest

from aiops_its.agent.benchmark import (
    BenchmarkAction,
    BenchmarkCapabilities,
    BenchmarkProtocolError,
    AiopsItsBenchmarkAgent,
    parse_fenced_action,
)


def _capabilities(*, allow_write: bool = False):
    return BenchmarkCapabilities.from_advertised(
        {
            "get_logs": {"description": "Read application logs"},
            "get_metrics": {"description": "Read metric samples"},
            "exec_shell": {"requires_write": True},
            "submit": {"description": "Submit benchmark answer"},
        },
        allow_write=allow_write,
    )


def test_parse_fenced_action_requires_one_literal_call():
    action = parse_fenced_action("Thought: inspect\n```\nget_logs('user-service', 'test-social-network')\n```", _capabilities())

    assert action.name == "get_logs"
    assert action.args == ("user-service", "test-social-network")
    assert action.requires_write is False


@pytest.mark.parametrize(
    "response",
    [
        "get_logs('service', 'namespace')",
        "```\nget_logs('service', 'namespace')\n```\n```\nsubmit('Yes')\n```",
        "```\nget_logs('service', 'namespace'); submit('Yes')\n```",
        "```\n__import__('os').system('whoami')\n```",
    ],
)
def test_parse_fenced_action_rejects_invalid_protocol(response):
    with pytest.raises(BenchmarkProtocolError):
        parse_fenced_action(response, _capabilities())


def test_benchmark_write_capability_is_explicitly_guarded():
    with pytest.raises(BenchmarkProtocolError, match="write action"):
        parse_fenced_action("```\nexec_shell('kubectl get pods')\n```", _capabilities())

    action = parse_fenced_action(
        "```\nexec_shell('kubectl get pods')\n```",
        _capabilities(allow_write=True),
    )
    assert action.requires_write is True


@pytest.mark.asyncio
async def test_adapter_emits_one_action_and_tracks_benchmark_history():
    async def decision(observation, state):
        if state["step"] == 0:
            return BenchmarkAction("get_metrics", args=("checkout", "test-checkout"))
        return "```\nsubmit('Yes')\n```"

    agent = AiopsItsBenchmarkAgent(
        decision,
        {"get_metrics": {}, "submit": {}},
        problem_id="latency-1",
        task_family="detection",
        session_id="session-1",
        max_steps=2,
    )

    first = await agent.get_action("The service is slow")
    second = await agent.get_action("Metric result: p95=2.1s")

    assert first == "```\nget_metrics('checkout', 'test-checkout')\n```"
    assert second == "```\nsubmit('Yes')\n```"
    assert [entry["action_name"] for entry in agent.history] == ["get_metrics", "submit"]
    assert agent.history[0]["step"] == 0


@pytest.mark.asyncio
async def test_adapter_enforces_step_budget():
    async def decision(observation, state):
        return "```\nsubmit('No')\n```"

    agent = AiopsItsBenchmarkAgent(decision, {"submit": {}}, max_steps=1)
    await agent.get_action("initial")
    with pytest.raises(BenchmarkProtocolError, match="step budget"):
        await agent.get_action("next")

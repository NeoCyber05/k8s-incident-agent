from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from k8s_incident_agent.actions.domain import ActionState
from k8s_incident_agent.agent.benchmark import (
    BenchmarkAction,
    BenchmarkCapabilities,
    BenchmarkProtocolError,
    AiopsItsBenchmarkAgent,
    classify_benchmark_action,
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


def test_aiopslab_action_metadata_overrides_missing_upstream_write_tag():
    caps = BenchmarkCapabilities.from_advertised(
        {"exec_shell": "Execute shell", "submit": "Submit", "get_logs": "Read logs"}
    )
    assert caps.actions["exec_shell"].requires_approval is True
    assert caps.actions["submit"].requires_approval is True
    assert caps.actions["get_logs"].requires_approval is False


def test_unknown_capability_defaults_to_approval_required():
    caps = BenchmarkCapabilities.from_advertised({"mystery_mutate": "Do something"})
    assert caps.actions["mystery_mutate"].requires_approval is True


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
async def test_shell_write_needs_exact_operator_command_approval() -> None:
    command = "kubectl set image deployment/geo hotel-reserv-geo=good:1 -n test-hotel-reservation"

    async def decision(observation, state):
        return BenchmarkAction("exec_shell", args=(command,))

    base = dict(
        available_actions={"exec_shell": {}, "submit": {}},
        problem_id="mitigation-1", task_family="mitigation", allow_write=True,
    )
    unapproved = AiopsItsBenchmarkAgent(decision, **base)
    with pytest.raises(BenchmarkProtocolError, match="exact operator approval"):
        await unapproved.get_action("observe")

    approved = AiopsItsBenchmarkAgent(decision, approved_commands=[command], **base)
    assert "kubectl set image" in await approved.get_action("observe")


@pytest.fixture
def action_service():
    service = AsyncMock()
    service.runner = AsyncMock()
    pending = SimpleNamespace(
        id="req-1",
        state=ActionState.AWAITING_APPROVAL,
        fingerprint="f" * 64,
    )
    service.propose = AsyncMock(return_value=pending)
    service.get = AsyncMock(return_value=pending)
    return service


@pytest.fixture
def repo(action_service):
    async def decide(request_id, **kwargs):
        updated = SimpleNamespace(
            id=request_id,
            state=ActionState.APPROVED,
            fingerprint="f" * 64,
        )
        action_service.get = AsyncMock(return_value=updated)
        return updated

    return SimpleNamespace(decide=decide, get=action_service.get)


@pytest.fixture
def agent(action_service):
    async def decision(observation, state):
        if "command result" in observation or "choose another" in observation:
            return BenchmarkAction("get_logs", args=("user-service", "test-hotel-reservation"))
        return BenchmarkAction(
            "exec_shell",
            args=("kubectl get svc -n test-hotel-reservation",),
        )

    return AiopsItsBenchmarkAgent(
        decision,
        {
            "get_logs": "Read logs",
            "exec_shell": "Execute shell",
            "submit": "Submit",
        },
        problem_id="user-service",
        task_family="mitigation",
        session_id="bench-1",
        action_service=action_service,
        namespace="test-hotel-reservation",
        advertised_components=["user-service"],
    )


async def approve(request_id, repo):
    return await repo.decide(
        request_id,
        decision="approved",
        fingerprint="f" * 64,
        actor_id="op-1",
        reason="benchmark operator approval",
    )


@pytest.mark.asyncio
async def test_mutating_action_creates_request_and_pauses_without_returning_command(agent, action_service):
    result = await agent.get_action("user-service targetPort is invalid")
    assert result == "```\nwait_for_approval()\n```"
    assert agent.pending_action_id is not None
    action_service.runner.execute.assert_not_called()


@pytest.mark.asyncio
async def test_approved_action_is_returned_once_then_observation_continues(agent, repo):
    await agent.get_action("user-service targetPort is invalid")
    await approve(agent.pending_action_id, repo)
    rendered = await agent.get_action("approval state changed")
    assert rendered.startswith("```\nexec_shell(")
    assert (await agent.get_action("command result")).startswith("```\n")


@pytest.mark.parametrize(
    ("family", "action"),
    [
        ("detection", BenchmarkAction("submit", args=("Yes",))),
        ("localization", BenchmarkAction("submit", args=(["user-service"],))),
        ("analysis", BenchmarkAction("submit", args=({"system_level": "Application", "fault_type": "Misconfiguration"},))),
        ("mitigation", BenchmarkAction("submit")),
    ],
)
def test_every_submission_requires_approval(family, action):
    assert classify_benchmark_action(
        family,
        action,
        advertised_components=["user-service"],
        verified=True,
    ).requires_approval is True


def test_invalid_detection_value_is_rejected():
    with pytest.raises(BenchmarkProtocolError):
        classify_benchmark_action("detection", BenchmarkAction("submit", args=("Maybe",)))


def test_unknown_localization_component_is_rejected():
    with pytest.raises(BenchmarkProtocolError):
        classify_benchmark_action(
            "localization",
            BenchmarkAction("submit", args=(["not-a-component"],)),
            advertised_components=["user-service"],
        )


def test_invalid_analysis_enums_are_rejected():
    with pytest.raises(BenchmarkProtocolError):
        classify_benchmark_action(
            "analysis",
            BenchmarkAction("submit", args=({"system_level": "Foo", "fault_type": "Bar"},)),
        )


def test_mitigation_submit_without_verification_is_rejected():
    with pytest.raises(BenchmarkProtocolError):
        classify_benchmark_action("mitigation", BenchmarkAction("submit"), verified=False)


@pytest.mark.asyncio
async def test_adapter_enforces_step_budget():
    async def decision(observation, state):
        return "```\nsubmit('No')\n```"

    agent = AiopsItsBenchmarkAgent(decision, {"submit": {}}, max_steps=1)
    await agent.get_action("initial")
    with pytest.raises(BenchmarkProtocolError, match="step budget"):
        await agent.get_action("next")

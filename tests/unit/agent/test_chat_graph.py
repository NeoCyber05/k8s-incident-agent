from __future__ import annotations

from types import SimpleNamespace

import pytest

from k8s_incident_agent.agent.chat.graph import run_chat_graph
from k8s_incident_agent.agent.chat.provider import FakeChatModelProvider, LiteLlmChatProvider
from k8s_incident_agent.agent.chat.schemas import ChatDecision, ChatToolCall
from k8s_incident_agent.agent.chat.service import SequencedEventSink
from k8s_incident_agent.agent.tools import ToolResult
import k8s_incident_agent.agent.chat.graph as chat_graph


class RecordingSink:
    def __init__(self):
        self.events = []

    def emit(self, event_type, payload):
        self.events.append(type("Event", (), {"type": event_type, "payload": payload})())


class RecordingRegistry:
    def __init__(self, registered_names=("query_prometheus",)):
        self.registered_names = set(registered_names)
        self.executed = []

    def get(self, name):
        return object() if name in self.registered_names else None

    def to_llm_tools(self):
        return [{"type": "function", "function": {"name": name}} for name in self.registered_names]

    async def execute(self, name, **kwargs):
        self.executed.append((name, kwargs))
        return ToolResult(status="success", summary=f"{name} completed", data={"value": 1})


class ContextRecordingProvider(FakeChatModelProvider):
    def __init__(self, decisions):
        super().__init__(decisions)
        self.answer_messages = []

    async def stream_answer(self, messages):
        self.answer_messages = list(messages)
        yield "Không có dữ liệu bất thường."


@pytest.mark.asyncio
async def test_agent_narration_precedes_tool_and_final_answer():
    sink = RecordingSink()
    registry = RecordingRegistry()
    provider = FakeChatModelProvider(
        [
            ChatDecision(
                kind="call_tool",
                message="Mình sẽ kiểm tra metric.",
                tool_calls=[ChatToolCall(id="call-1", name="query_prometheus", arguments={"query": "up"})],
            ),
            ChatDecision(kind="respond", message="Metric cho thấy baseline đã bị lệch."),
        ]
    )

    await run_chat_graph("Kiểm tra CPU", [], provider, registry, sink, run_id="00000000-0000-0000-0000-000000000001")

    assert [event.type for event in sink.events] == [
        "agent_message",
        "tool_started",
        "tool_completed",
        "answer_started",
        "answer_delta",
    ]
    assert sink.events[0].payload["content"].startswith("Mình sẽ")
    assert sink.events[1].payload["tool_call_id"] == "call-1"


@pytest.mark.asyncio
async def test_unknown_tool_is_rejected_before_execution():
    sink = RecordingSink()
    registry = RecordingRegistry()
    provider = FakeChatModelProvider(
        [
            ChatDecision(
                kind="call_tool",
                message="Mình sẽ kiểm tra.",
                tool_calls=[ChatToolCall(id="call-unknown", name="delete_cluster", arguments={"cluster": "prod"})],
            )
        ]
    )

    with pytest.raises(ValueError, match="not registered"):
        await run_chat_graph("Xóa cluster", [], provider, registry, sink, run_id="00000000-0000-0000-0000-000000000002")
    assert registry.executed == []


@pytest.mark.asyncio
async def test_graph_does_not_execute_the_same_tool_request_twice():
    sink = RecordingSink()
    registry = RecordingRegistry()
    repeated_call = ChatToolCall(
        id="call-repeat",
        name="query_prometheus",
        arguments={"query": "up"},
    )
    provider = FakeChatModelProvider(
        [
            ChatDecision(kind="call_tool", message="Kiểm tra metric.", tool_calls=[repeated_call]),
            ChatDecision(kind="call_tool", message=".", tool_calls=[repeated_call]),
        ],
        answer="Đã tổng hợp kết quả.",
    )

    await run_chat_graph(
        "Kiểm tra CPU",
        [],
        provider,
        registry,
        sink,
        run_id="00000000-0000-0000-0000-000000000004",
    )

    assert [event.type for event in sink.events].count("tool_started") == 1
    assert registry.executed == [("query_prometheus", {"query": "up"})]
    assert not any(event.type == "agent_message" and event.payload["content"] == "." for event in sink.events)


@pytest.mark.asyncio
async def test_final_answer_context_keeps_internal_observations_out_of_assistant_speech():
    sink = RecordingSink()
    registry = RecordingRegistry()
    provider = ContextRecordingProvider(
        [
            ChatDecision(
                kind="call_tool",
                message="Mình sẽ kiểm tra metrics.",
                tool_calls=[ChatToolCall(id="call-context", name="query_prometheus", arguments={"query": "up"})],
            ),
            ChatDecision(kind="respond", message=""),
        ]
    )

    await run_chat_graph(
        "Có tín hiệu nào đang bất thường không?",
        [],
        provider,
        registry,
        sink,
        run_id="00000000-0000-0000-0000-000000000005",
    )

    assert provider.answer_messages[-1] == {
        "role": "user",
        "content": "Có tín hiệu nào đang bất thường không?",
    }
    assert not any(
        "Read-only tool observation" in str(message.get("content", ""))
        for message in provider.answer_messages
    )
    assert any(
        message["role"] == "system" and '"name": "query_prometheus"' in message["content"]
        for message in provider.answer_messages
    )


class EnvelopeLeakingProvider(FakeChatModelProvider):
    async def stream_answer(self, messages):
        for chunk in ("kind: resp", "ond\nmessage: Chưa có ", "hành động nào được thực hiện.", "\ntool_", "calls: []"):
            yield chunk


@pytest.mark.asyncio
async def test_final_answer_strips_leaked_decision_envelope():
    sink = RecordingSink()
    provider = EnvelopeLeakingProvider([ChatDecision(kind="respond", message="")])

    await run_chat_graph(
        "Xin chào", [], provider, RecordingRegistry(), sink,
        run_id="00000000-0000-0000-0000-000000000006",
    )

    streamed = "".join(event.payload["content"] for event in sink.events if event.type == "answer_delta")
    assert streamed == "Chưa có hành động nào được thực hiện."


@pytest.mark.parametrize(
    "chunks",
    [
        ("Dòng một\nDòng ", "hai\n- kiểm tra ", "kind: không phải envelope"),
        ("kin", "dly note: ok"),
        ("",),
    ],
)
def test_answer_sanitizer_preserves_ordinary_answers(chunks):
    sanitizer = chat_graph._AnswerSanitizer()

    streamed = "".join(sanitizer.feed(chunk) for chunk in chunks) + sanitizer.finish()

    assert streamed == "".join(chunks)


def test_sequenced_event_sink_redacts_sensitive_values():
    import asyncio

    queue = asyncio.Queue()
    sink = SequencedEventSink("00000000-0000-0000-0000-000000000003", queue)
    first = sink.emit("tool_started", {"arguments": {"token": "secret", "query": "up"}})
    second = sink.emit("tool_completed", {"summary": "x" * 1000})

    assert (first.sequence, second.sequence) == (1, 2)
    assert first.payload["arguments"]["token"] == "[redacted]"
    assert len(second.payload["summary"]) == 512


def test_litellm_native_tool_call_becomes_public_chat_decision():
    message = SimpleNamespace(
        content=None,
        tool_calls=[
            SimpleNamespace(
                id="call-native",
                function=SimpleNamespace(
                    name="query_prometheus",
                    arguments='{"query":"up"}',
                ),
            )
        ],
    )

    decision = LiteLlmChatProvider._tool_call_decision(message)

    assert decision is not None
    assert decision.kind == "call_tool"
    assert decision.message.startswith("Trợ lý sẽ truy vấn")
    assert decision.tool_calls[0].arguments == {"query": "up"}


def test_litellm_normalizes_oversized_provider_tool_call_id():
    message = SimpleNamespace(
        content=None,
        tool_calls=[
            SimpleNamespace(
                id="call_" + ("signature" * 80),
                function=SimpleNamespace(name="query_prometheus", arguments="{}"),
            )
        ],
    )

    decision = LiteLlmChatProvider._tool_call_decision(message)

    assert decision is not None
    assert decision.tool_calls[0].id.startswith("tool-call-")
    assert len(decision.tool_calls[0].id) <= 128


def test_litellm_fallback_narration_does_not_expose_internal_lab_tool_name():
    message = SimpleNamespace(
        content=None,
        tool_calls=[
            SimpleNamespace(
                id="call-lab",
                function=SimpleNamespace(name="inspect_lab_runs", arguments='{"limit":5}'),
            )
        ],
    )

    decision = LiteLlmChatProvider._tool_call_decision(message)

    assert decision is not None
    assert "phiên mô phỏng" in decision.message.casefold()
    assert "inspect_lab_runs" not in decision.message


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("Hệ thống đang như thế nào?", True),
        ("Kiểm tra CPU của checkout", True),
        ("Có log lỗi mới nào không?", True),
        ("xử lý hộ tôi", True),
        ("Khắc phục giúp mình với", True),
        ("Xin chào", False),
        ("Bạn có thể hỗ trợ gì?", False),
    ],
)
def test_operational_requests_require_live_evidence(message, expected):
    assert chat_graph.request_requires_evidence(message) is expected


@pytest.mark.parametrize(
    ("message", "expected_name"),
    [
        ("Hệ thống đang như thế nào?", "query_prometheus_metric"),
        ("Kiểm tra log lỗi mới nhất", "query_loki_logs"),
        ("Tìm runbook xử lý timeout", "search_runbooks"),
        ("Có sự cố nào trong mô phỏng đang chạy?", "inspect_lab_runs"),
        ("xử lý hộ tôi", "inspect_active_alerts"),
    ],
)
def test_grounding_policy_limits_first_check_to_the_relevant_source(message, expected_name):
    tools = [
        {"type": "function", "function": {"name": "query_prometheus_metric"}},
        {"type": "function", "function": {"name": "query_loki_logs"}},
        {"type": "function", "function": {"name": "search_runbooks"}},
        {"type": "function", "function": {"name": "inspect_lab_runs"}},
        {"type": "function", "function": {"name": "inspect_active_alerts"}},
    ]

    selected = chat_graph.select_evidence_tools(message, tools)

    assert [tool["function"]["name"] for tool in selected] == [expected_name]


@pytest.mark.asyncio
async def test_litellm_provider_requires_a_native_tool_for_grounded_turn(monkeypatch):
    captured = {}

    async def fake_completion(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(
                        content=None,
                        tool_calls=[
                            SimpleNamespace(
                                id="call-grounded",
                                function=SimpleNamespace(
                                    name="query_prometheus",
                                    arguments='{"query":"up"}',
                                ),
                            )
                        ],
                    )
                )
            ]
        )

    monkeypatch.setattr("k8s_incident_agent.agent.chat.provider.litellm.acompletion", fake_completion)
    provider = LiteLlmChatProvider(model="test/model", api_key="test-key")

    decision = await provider.decide(
        [{"role": "user", "content": "Hệ thống đang như thế nào?"}],
        [{"type": "function", "function": {"name": "query_prometheus"}}],
        require_tool=True,
    )

    assert captured["tool_choice"] == "required"
    assert decision.kind == "call_tool"


@pytest.mark.asyncio
async def test_litellm_provider_uses_injected_system_prompt(monkeypatch):
    captured = {}

    async def fake_completion(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content='{"kind":"respond","message":"ok","tool_calls":[]}', tool_calls=None))]
        )

    monkeypatch.setattr("k8s_incident_agent.agent.chat.provider.litellm.acompletion", fake_completion)
    provider = LiteLlmChatProvider(model="test/model", api_key="test-key")
    await provider.decide(
        [{"role": "user", "content": "Xin chào"}],
        [],
        system_prompt="Persona-neutral prompt",
    )
    assert captured["messages"][0]["content"] == "Persona-neutral prompt"

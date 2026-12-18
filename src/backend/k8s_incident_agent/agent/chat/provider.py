"""LLM boundary for the conversational graph.

The graph owns routing and tool execution. This adapter only turns model
output into a typed decision or streams final answer text.
"""

from __future__ import annotations

import json
from hashlib import sha256
from typing import Any, AsyncIterator, Protocol, Sequence

import litellm

from k8s_incident_agent.agent.chat.schemas import ChatDecision
from k8s_incident_agent.llm.runtime import LlmConnection, resolve_llm_for
from k8s_incident_agent.llm.contracts import ResolvedLlm
from k8s_incident_agent.llm.execution import record_attempt, record_response
from k8s_incident_agent.platform_kernel.observability import get_logger

logger = get_logger("k8s_incident_agent.agent.chat")

_PUBLIC_TOOL_NAMES = {
    "query_prometheus_metric": "dữ liệu metrics từ Prometheus",
    "query_loki_logs": "logs từ Loki",
    "search_runbooks": "kho runbook",
    "inspect_lab_runs": "trạng thái các phiên mô phỏng",
    "load_skill": "playbook vận hành",
}


class ChatModelProvider(Protocol):
    async def decide(
        self,
        messages: Sequence[dict[str, Any]],
        tools: list[dict[str, Any]],
        *,
        require_tool: bool = False,
        system_prompt: str | None = None,
    ) -> ChatDecision:
        ...

    async def stream_answer(self, messages: Sequence[dict[str, Any]]) -> AsyncIterator[str]:
        ...


class LiteLlmChatProvider:
    def __init__(
        self,
        model: str | None = None,
        api_key: str | None = None,
        base_url: str | None = None,
        timeout: float | None = None,
        *,
        resolved: ResolvedLlm | None = None,
    ) -> None:
        # None = follow the operator-selected connection (LLM settings page).
        self.model = model
        self.api_key = api_key
        self.base_url = base_url
        self.timeout = timeout
        self.resolved = resolved
        self.execution_snapshot = resolved.snapshot if resolved else None

    async def _connection(self) -> LlmConnection:
        if self.resolved is not None:
            return self.resolved.connection
        return await resolve_llm_for(
            model=self.model, api_key=self.api_key, base_url=self.base_url, timeout=self.timeout
        )

    @staticmethod
    def _response_model(response: Any) -> str | None:
        model = getattr(response, "model", None)
        return str(model) if model else None

    _DEFAULT_SYSTEM_PROMPT = (
        "You are the K8s Incident Agent operations assistant with controlled, approval-gated "
        "actions. Use read tools to observe systems. Write tools only create approval "
        "requests and never execute immediately. Return JSON with exactly: kind "
        "('respond' or 'call_tool'), message (brief user-facing narration, never private "
        "chain-of-thought), and tool_calls (id, name, arguments). If tools are needed, "
        "explain the next check in message before selecting them. Use the same language "
        "as the user's latest message and a concise professional tone. Never invent "
        "tool results or claim that a mutation already happened."
    )

    @staticmethod
    def _decision_messages(
        messages: Sequence[dict[str, Any]],
        system_prompt: str | None = None,
    ) -> list[dict[str, Any]]:
        return [
            {
                "role": "system",
                "content": system_prompt or LiteLlmChatProvider._DEFAULT_SYSTEM_PROMPT,
            },
            *messages,
        ]

    @staticmethod
    def _tool_call_decision(message: Any) -> ChatDecision | None:
        native_calls = getattr(message, "tool_calls", None) or []
        if not native_calls:
            return None

        calls = []
        for index, native_call in enumerate(native_calls):
            function = getattr(native_call, "function", None)
            name = getattr(function, "name", "")
            raw_arguments = getattr(function, "arguments", "{}") or "{}"
            try:
                arguments = json.loads(raw_arguments) if isinstance(raw_arguments, str) else raw_arguments
            except json.JSONDecodeError:
                arguments = {}
            raw_call_id = str(getattr(native_call, "id", None) or f"tool-call-{index + 1}")
            call_id = (
                raw_call_id
                if len(raw_call_id) <= 128
                else f"tool-call-{sha256(raw_call_id.encode('utf-8')).hexdigest()[:24]}"
            )
            calls.append({"id": str(call_id), "name": str(name), "arguments": arguments})

        content = getattr(message, "content", None)
        narration = str(content).strip() if content else ""
        if not narration:
            names = ", ".join(_PUBLIC_TOOL_NAMES.get(call["name"], call["name"]) for call in calls)
            narration = f"Trợ lý sẽ truy vấn {names} để thu thập dữ liệu cần thiết."
        return ChatDecision(kind="call_tool", message=narration[:2_000], tool_calls=calls)

    @staticmethod
    def _text_decision(content: Any) -> ChatDecision:
        text = str(content or "").strip()
        if not text:
            return ChatDecision(kind="respond", message="Mình chưa nhận được nội dung trả lời từ model.")
        try:
            return ChatDecision.model_validate_json(text)
        except (ValueError, TypeError):
            return ChatDecision(kind="respond", message=text[:2_000])

    async def decide(
        self,
        messages: Sequence[dict[str, Any]],
        tools: list[dict[str, Any]],
        *,
        require_tool: bool = False,
        system_prompt: str | None = None,
    ) -> ChatDecision:
        connection = await self._connection()
        request: dict[str, Any] = {
            **connection.completion_kwargs(),
            "messages": self._decision_messages(messages, system_prompt),
            "tools": tools or None,
            "timeout": connection.timeout_seconds,
        }
        # Gemini rejects response_format=json_object when function calling is
        # enabled. Native tool calls are already structured, so only request a
        # JSON response when there are no tools available.
        if not tools:
            request["response_format"] = {"type": "json_object"}
        elif require_tool:
            request["tool_choice"] = "required"
        self.execution_snapshot = record_attempt(self.execution_snapshot)
        response = await litellm.acompletion(**request)
        self.execution_snapshot = record_response(self.execution_snapshot, self._response_model(response))
        model_message = response.choices[0].message
        return self._tool_call_decision(model_message) or self._text_decision(model_message.content)

    async def stream_answer(self, messages: Sequence[dict[str, Any]]) -> AsyncIterator[str]:
        connection = await self._connection()
        self.execution_snapshot = record_attempt(self.execution_snapshot)
        response = await litellm.acompletion(
            **connection.completion_kwargs(),
            messages=[
                {
                    "role": "system",
                    "content": (
                        "Answer the operator using only the conversation and tool observations. "
                        "Be concise, cite concrete observations, state limitations, and do not "
                        "reveal private chain-of-thought. Write the entire answer in the same "
                        "language as the user's latest message. Translate tool summaries instead "
                        "of copying them, and never reproduce internal evidence wrappers or field labels. "
                        "Maintain a professional operations tone. Reply in plain prose or Markdown only; "
                        "never emit decision fields such as kind, message, or tool_calls. Never claim "
                        "that a remediation or recovery was started unless a tool observation proves it."
                    ),
                },
                *messages,
            ],
            timeout=connection.timeout_seconds,
            stream=True,
        )
        async for chunk in response:
            self.execution_snapshot = record_response(
                self.execution_snapshot, getattr(chunk, "model", None)
            )
            delta = getattr(chunk.choices[0].delta, "content", None)
            if delta:
                yield str(delta)


class FakeChatModelProvider:
    """Small deterministic provider used by focused graph tests."""

    def __init__(self, decisions: list[ChatDecision], answer: str = "") -> None:
        self.decisions = list(decisions)
        self.answer = answer
        self.messages: list[dict[str, Any]] = []

    async def decide(
        self,
        messages: Sequence[dict[str, Any]],
        tools: list[dict[str, Any]],
        *,
        require_tool: bool = False,
        system_prompt: str | None = None,
    ) -> ChatDecision:
        self.messages = list(messages)
        if not self.decisions:
            raise RuntimeError("fake provider has no scripted decision")
        return self.decisions.pop(0)

    async def stream_answer(self, messages: Sequence[dict[str, Any]]) -> AsyncIterator[str]:
        self.messages = list(messages)
        if self.answer:
            yield self.answer

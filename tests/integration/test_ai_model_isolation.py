from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

from k8s_incident_agent.agent.chat.provider import LiteLlmChatProvider
from k8s_incident_agent.llm.contracts import LlmExecutionSnapshot, ResolvedLlm
from k8s_incident_agent.llm.runtime import LlmConnection
from k8s_incident_agent.rca.providers import LiteLlmProvider
import k8s_incident_agent.agent.chat.provider as chat_provider_module


def resolved(provider: str, name: str, model: str, key: str, purpose: str) -> ResolvedLlm:
    connection = LlmConnection(
        provider=provider, model=model, api_key=key,
        base_url="https://gateway.example/v1" if provider == "openai_compatible" else None,
        timeout_seconds=20, source="database",
    )
    snapshot = LlmExecutionSnapshot(
        purpose=purpose,
        connection_id=str(uuid4()),
        connection_name=name,
        provider=provider,
        requested_model=model,
        selection_source="session" if purpose == "assistant" else "purpose",
        connection_revision=1,
        binding_revision=2,
        resolved_at=datetime.now(timezone.utc),
    )
    return ResolvedLlm(connection, snapshot)


def test_concurrent_chat_and_rca_keep_each_resolved_model_and_key(monkeypatch):
    requests: list[tuple[str, str | None]] = []
    response = SimpleNamespace(
        model="upstream-response",
        usage=None,
        choices=[SimpleNamespace(message=SimpleNamespace(content="{}", tool_calls=[]))],
    )

    async def completion(**kwargs):
        # Let concurrent calls interleave after capturing the immutable request.
        requests.append((kwargs["model"], kwargs["api_key"]))
        await asyncio.sleep(0)
        return response

    monkeypatch.setattr(chat_provider_module.litellm, "acompletion", completion)
    first = LiteLlmChatProvider(resolved=resolved("gemini", "Gemini A", "gemini-a", "key-gemini-a", "assistant"))
    second = LiteLlmChatProvider(resolved=resolved("openai_compatible", "Gateway B", "gateway-b", "key-gateway-b", "assistant"))
    rca = LiteLlmProvider(resolved=resolved("gemini", "Gemini RCA", "gemini-rca", "key-gemini-rca", "rca"))

    async def run():
        await asyncio.gather(
            first.decide([], [], system_prompt="test"),
            second.decide([], [], system_prompt="test"),
            rca._completion(messages=[]),
        )

    asyncio.run(run())

    assert set(requests) == {
        ("gemini/gemini-a", "key-gemini-a"),
        ("openai/gateway-b", "key-gateway-b"),
        ("gemini/gemini-rca", "key-gemini-rca"),
    }
    assert first.execution_snapshot.invocation_status == "responded"
    assert second.execution_snapshot.invocation_status == "responded"
    assert rca.execution_snapshot.invocation_status == "responded"
    assert first.execution_snapshot.requested_model == "gemini-a"
    assert second.execution_snapshot.requested_model == "gateway-b"
    assert rca.execution_snapshot.requested_model == "gemini-rca"

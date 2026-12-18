"""Unit tests for chat sessions message, run, event, and binding document serialization."""

from datetime import datetime, timezone
import uuid
import pytest

from k8s_incident_agent.chat_sessions.domain import (
    ActorSource,
    BindingKind,
    ChatChannelBinding,
    ChatMessage,
    ChatRun,
    ChatRunState,
    ChatSessionEvent,
    MessageRole,
)
from k8s_incident_agent.chat_sessions.documents import (
    chat_channel_binding_from_document,
    chat_channel_binding_to_document,
    chat_message_from_document,
    chat_message_to_document,
    chat_run_from_document,
    chat_run_to_document,
    chat_session_event_from_document,
    chat_session_event_to_document,
)


def test_chat_message_round_trip():
    now = datetime.now(timezone.utc)
    msg = ChatMessage(
        id=f"msg-{uuid.uuid4().hex[:8]}",
        session_id=f"sess-{uuid.uuid4().hex[:8]}",
        role=MessageRole.USER,
        actor_source=ActorSource.TELEGRAM,
        actor_id="user-123",
        actor_display_name="Alice",
        content="Hello AIOps",
        created_at=now,
        run_id=f"run-{uuid.uuid4().hex[:8]}",
    )

    doc = chat_message_to_document(msg)
    assert doc["_id"] == msg.id
    assert doc["role"] == "USER"
    assert doc["actor_source"] == "TELEGRAM"

    restored = chat_message_from_document(doc)
    assert restored.id == msg.id
    assert restored.role == MessageRole.USER
    assert restored.actor_source == ActorSource.TELEGRAM
    assert restored.content == msg.content
    assert restored.actor_id == msg.actor_id


def test_chat_run_round_trip():
    now = datetime.now(timezone.utc)
    run = ChatRun(
        id=f"run-{uuid.uuid4().hex[:8]}",
        session_id=f"sess-{uuid.uuid4().hex[:8]}",
        input_message_id=None,
        state=ChatRunState.RUNNING,
        started_at=now,
        lease_expires_at=now,
        claim_token="claim-tok-123",
        claimed_by="worker-1",
        last_error_code="TIMEOUT",
    )

    doc = chat_run_to_document(run)
    assert doc["_id"] == run.id
    assert doc["state"] == "RUNNING"
    assert doc["error_code"] == "TIMEOUT"

    restored = chat_run_from_document(doc)
    assert restored.id == run.id
    assert restored.state == ChatRunState.RUNNING
    assert restored.claim_token == run.claim_token
    assert restored.last_error_code == "TIMEOUT"


def test_chat_session_event_round_trip():
    now = datetime.now(timezone.utc)
    event = ChatSessionEvent(
        id=f"evt-{uuid.uuid4().hex[:8]}",
        session_id=f"sess-{uuid.uuid4().hex[:8]}",
        sequence=5,
        event_type="user_message",
        payload={"text": "Investigate pod crash"},
        actor_source=ActorSource.WEB,
        actor_id="operator-1",
        run_id=f"run-{uuid.uuid4().hex[:8]}",
        created_at=now,
    )

    doc = chat_session_event_to_document(event)
    assert doc["_id"] == event.id
    assert doc["sequence"] == 5
    assert doc["event_type"] == "user_message"

    restored = chat_session_event_from_document(doc)
    assert restored.id == event.id
    assert restored.sequence == 5
    assert restored.payload == event.payload
    assert restored.actor_source == ActorSource.WEB


def test_chat_channel_binding_round_trip():
    now = datetime.now(timezone.utc)
    binding = ChatChannelBinding(
        id=f"bind-{uuid.uuid4().hex[:8]}",
        session_id=f"sess-{uuid.uuid4().hex[:8]}",
        channel="TELEGRAM",
        external_chat_id="123456",
        external_message_id="7890",
        binding_kind=BindingKind.ALERT_NOTIFICATION,
        notification_thread_id="thread-xyz",
        created_at=now,
    )

    doc = chat_channel_binding_to_document(binding)
    assert doc["_id"] == binding.id
    assert doc["channel"] == "TELEGRAM"
    assert doc["binding_kind"] == "ALERT_NOTIFICATION"

    restored = chat_channel_binding_from_document(doc)
    assert restored.id == binding.id
    assert restored.binding_kind == BindingKind.ALERT_NOTIFICATION
    assert restored.notification_thread_id == "thread-xyz"

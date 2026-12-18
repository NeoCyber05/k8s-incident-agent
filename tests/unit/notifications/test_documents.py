"""Unit tests for notifications document mapping."""

from datetime import datetime, timezone
import pytest

from k8s_incident_agent.notifications.documents import (
    document_to_notification_attempt,
    document_to_notification_thread,
    notification_attempt_to_document,
    notification_thread_to_document,
)
from k8s_incident_agent.notifications.domain import (
    NotificationAttempt,
    NotificationChannel,
    NotificationPhase,
    NotificationState,
    NotificationThread,
)


def test_notification_attempt_document_roundtrip():
    now = datetime.now(timezone.utc)
    attempt = NotificationAttempt(
        id="att-1",
        channel=NotificationChannel.TELEGRAM,
        alert_id="alt-1",
        run_id="run-1",
        dedup_key="TELEGRAM:alt-1:run-1:INITIAL:1:v1",
        state=NotificationState.PENDING,
        attempt=1,
        provider_message_id="msg-101",
        created_at=now,
        phase=NotificationPhase.INITIAL,
        source_revision=1,
    )

    doc = notification_attempt_to_document(attempt)
    assert doc["_id"] == "att-1"
    assert doc["channel"] == "TELEGRAM"
    assert doc["state"] == "PENDING"
    assert doc["dedup_key"] == "TELEGRAM:alt-1:run-1:INITIAL:1:v1"

    restored = document_to_notification_attempt(doc)
    assert restored.id == "att-1"
    assert restored.channel == NotificationChannel.TELEGRAM
    assert restored.state == NotificationState.PENDING
    assert restored.provider_message_id == "msg-101"
    assert restored.status == "PENDING"


def test_notification_thread_document_roundtrip():
    now = datetime.now(timezone.utc)
    thread = NotificationThread(
        id="thr-1",
        alert_id="alt-1",
        run_id="run-1",
        channel=NotificationChannel.TELEGRAM,
        chat_id="chat-99",
        provider_message_id="msg-101",
        current_phase=NotificationPhase.INITIAL,
        content_checksum="chk-hash",
        created_at=now,
    )

    doc = notification_thread_to_document(thread)
    assert doc["_id"] == "thr-1"
    assert doc["channel"] == "TELEGRAM"
    assert doc["chat_id"] == "chat-99"

    restored = document_to_notification_thread(doc)
    assert restored.id == "thr-1"
    assert restored.channel == NotificationChannel.TELEGRAM
    assert restored.chat_id == "chat-99"
    assert restored.current_phase == NotificationPhase.INITIAL

"""Unit tests for telegram chat document serialization and round-trip."""

from datetime import datetime, timezone
from types import SimpleNamespace
import uuid
import pytest

from k8s_incident_agent.telegram_chat.documents import (
    telegram_action_callback_from_document,
    telegram_action_callback_to_document,
    telegram_action_card_from_document,
    telegram_action_card_to_document,
    telegram_chat_target_from_document,
    telegram_chat_target_to_document,
    telegram_message_from_document,
    telegram_message_to_document,
    telegram_tool_message_from_document,
    telegram_tool_message_to_document,
    telegram_update_from_document,
    telegram_update_to_document,
)


def test_telegram_update_document_round_trip():
    now = datetime.now(timezone.utc)
    update = SimpleNamespace(
        update_id=1001,
        message_id=555,
        chat_id=12345,
        user_id=67890,
        username="dev_user",
        text="/help",
        state="QUEUED",
        attempts=0,
        available_at=now,
        claimed_at=None,
        completed_at=None,
        run_id=None,
        last_error_code=None,
        reply_to_message_id=None,
        callback_query_id=None,
        callback_data=None,
        session_id=None,
        created_at=now,
    )

    doc = telegram_update_to_document(update)
    assert doc["_id"] == 1001
    assert doc["chat_id"] == 12345
    assert doc["state"] == "QUEUED"

    restored = telegram_update_from_document(doc)
    assert restored["update_id"] == 1001
    assert restored["chat_id"] == 12345
    assert restored["text"] == "/help"


def test_telegram_action_card_document_round_trip():
    now = datetime.now(timezone.utc)
    card = SimpleNamespace(
        id=str(uuid.uuid4()),
        action_request_id=f"act-{uuid.uuid4().hex[:8]}",
        session_id=f"sess-{uuid.uuid4().hex[:8]}",
        chat_id=12345,
        message_id=999,
        reply_to_message_id=None,
        desired_action_lock_version=1,
        rendered_action_lock_version=1,
        rendered_state="AWAITING_APPROVAL",
        delivery_state="DELIVERED",
        available_at=now,
        claimed_at=None,
        lease_expires_at=None,
        claim_token=None,
        claimed_by=None,
        attempt_count=1,
        last_error_code=None,
        last_error_message=None,
        created_at=now,
        updated_at=now,
    )

    doc = telegram_action_card_to_document(card)
    assert doc["_id"] == card.id
    assert doc["action_request_id"] == card.action_request_id
    assert doc["delivery_state"] == "DELIVERED"

    restored = telegram_action_card_from_document(doc)
    assert restored["id"] == card.id
    assert restored["action_request_id"] == card.action_request_id
    assert restored["rendered_state"] == "AWAITING_APPROVAL"


def test_telegram_action_callback_document_round_trip():
    now = datetime.now(timezone.utc)
    cb = SimpleNamespace(
        id="tok-1234567890abcdefgh",
        card_id=f"card-{uuid.uuid4().hex[:8]}",
        intent="APPROVE_CONFIRM",
        bound_user_id=67890,
        reason_code=None,
        prompt_message_id=123,
        expires_at=now,
        consumed_at=None,
        action_fingerprint_snapshot="fp-abc-123",
        card_message_id_snapshot=999,
        created_at=now,
    )

    doc = telegram_action_callback_to_document(cb)
    assert doc["_id"] == cb.id
    assert doc["intent"] == "APPROVE_CONFIRM"
    assert doc["action_fingerprint_snapshot"] == "fp-abc-123"

    restored = telegram_action_callback_from_document(doc)
    assert restored["id"] == cb.id
    assert restored["intent"] == "APPROVE_CONFIRM"
    assert restored["bound_user_id"] == 67890

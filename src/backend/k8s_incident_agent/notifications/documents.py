"""BSON document serialization and deserialization for notifications."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from k8s_incident_agent.notifications.domain import (
    NotificationAttempt,
    NotificationChannel,
    NotificationPhase,
    NotificationState,
    NotificationThread,
)


def ensure_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def notification_attempt_to_document(attempt: NotificationAttempt) -> dict[str, Any]:
    return {
        "_id": attempt.id,
        "channel": attempt.channel.value if isinstance(attempt.channel, NotificationChannel) else str(attempt.channel),
        "alert_id": attempt.alert_id,
        "run_id": attempt.run_id,
        "dedup_key": attempt.dedup_key,
        "state": attempt.state.value if isinstance(attempt.state, NotificationState) else str(attempt.state),
        "attempt": int(attempt.attempt),
        "provider_message_id": attempt.provider_message_id,
        "last_error": attempt.last_error,
        "created_at": ensure_utc(attempt.created_at),
        "updated_at": ensure_utc(attempt.updated_at),
        "claimed_at": ensure_utc(attempt.claimed_at) if attempt.claimed_at else None,
        "phase": attempt.phase.value if isinstance(attempt.phase, NotificationPhase) else str(attempt.phase),
        "source_revision": int(attempt.source_revision),
        "available_at": ensure_utc(attempt.available_at),
        "lease_expires_at": ensure_utc(attempt.lease_expires_at) if attempt.lease_expires_at else None,
        "claim_token": attempt.claim_token,
        "claimed_by": attempt.claimed_by,
    }


def document_to_notification_attempt(doc: dict[str, Any]) -> NotificationAttempt:
    return NotificationAttempt(
        id=doc["_id"],
        channel=NotificationChannel(doc["channel"]),
        alert_id=doc["alert_id"],
        run_id=doc["run_id"],
        dedup_key=doc["dedup_key"],
        state=NotificationState(doc["state"]),
        attempt=int(doc.get("attempt", 0)),
        provider_message_id=doc.get("provider_message_id"),
        last_error=doc.get("last_error"),
        created_at=ensure_utc(doc.get("created_at")),
        updated_at=ensure_utc(doc.get("updated_at")),
        claimed_at=ensure_utc(doc.get("claimed_at")),
        phase=NotificationPhase(doc.get("phase", NotificationPhase.INITIAL.value)),
        source_revision=int(doc.get("source_revision", 1)),
        available_at=ensure_utc(doc.get("available_at")),
        lease_expires_at=ensure_utc(doc.get("lease_expires_at")),
        claim_token=doc.get("claim_token"),
        claimed_by=doc.get("claimed_by"),
    )


def notification_thread_to_document(thread: NotificationThread) -> dict[str, Any]:
    return {
        "_id": thread.id,
        "alert_id": thread.alert_id,
        "run_id": thread.run_id,
        "channel": thread.channel.value if isinstance(thread.channel, NotificationChannel) else str(thread.channel),
        "chat_id": thread.chat_id,
        "provider_message_id": thread.provider_message_id,
        "current_phase": thread.current_phase.value if thread.current_phase else None,
        "content_checksum": thread.content_checksum,
        "created_at": ensure_utc(thread.created_at),
        "updated_at": ensure_utc(thread.updated_at),
    }


def document_to_notification_thread(doc: dict[str, Any]) -> NotificationThread:
    return NotificationThread(
        id=doc["_id"],
        alert_id=doc["alert_id"],
        run_id=doc["run_id"],
        channel=NotificationChannel(doc["channel"]),
        chat_id=doc.get("chat_id"),
        provider_message_id=doc.get("provider_message_id"),
        current_phase=NotificationPhase(doc["current_phase"]) if doc.get("current_phase") else None,
        content_checksum=doc.get("content_checksum"),
        created_at=ensure_utc(doc.get("created_at")),
        updated_at=ensure_utc(doc.get("updated_at")),
    )

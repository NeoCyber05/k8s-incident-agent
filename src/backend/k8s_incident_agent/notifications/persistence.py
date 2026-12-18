from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional

from k8s_incident_agent.notifications.domain import (
    NotificationAttempt,
    NotificationChannel,
    NotificationPhase,
    NotificationState,
    NotificationThread,
)


def _ensure_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


@dataclass
class NotificationAttemptModel:
    id: str = ""
    channel: str = ""
    alert_id: str = ""
    run_id: str = ""
    dedup_key: str = ""
    state: str = ""
    attempt: int = 0
    provider_message_id: Optional[str] = None
    last_error: Optional[str] = None
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    claimed_at: Optional[datetime] = None
    phase: str = NotificationPhase.INITIAL.value
    source_revision: int = 1
    available_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    lease_expires_at: Optional[datetime] = None
    claim_token: Optional[str] = None
    claimed_by: Optional[str] = None

    def to_domain(self) -> NotificationAttempt:
        return NotificationAttempt(
            id=self.id,
            channel=NotificationChannel(self.channel),
            alert_id=self.alert_id,
            run_id=self.run_id,
            dedup_key=self.dedup_key,
            state=NotificationState(self.state),
            attempt=self.attempt,
            provider_message_id=self.provider_message_id,
            last_error=self.last_error,
            created_at=_ensure_utc(self.created_at),
            updated_at=_ensure_utc(self.updated_at),
            claimed_at=_ensure_utc(self.claimed_at),
            phase=NotificationPhase(self.phase),
            source_revision=self.source_revision,
            available_at=_ensure_utc(self.available_at),
            lease_expires_at=_ensure_utc(self.lease_expires_at),
            claim_token=self.claim_token,
            claimed_by=self.claimed_by,
        )


@dataclass
class NotificationThreadModel:
    id: str = ""
    alert_id: str = ""
    run_id: str = ""
    channel: str = ""
    chat_id: Optional[str] = None
    provider_message_id: Optional[str] = None
    current_phase: Optional[str] = None
    content_checksum: Optional[str] = None
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def to_domain(self) -> NotificationThread:
        return NotificationThread(
            id=self.id,
            alert_id=self.alert_id,
            run_id=self.run_id,
            channel=NotificationChannel(self.channel),
            chat_id=self.chat_id,
            provider_message_id=self.provider_message_id,
            current_phase=(
                NotificationPhase(self.current_phase) if self.current_phase else None
            ),
            content_checksum=self.content_checksum,
            created_at=_ensure_utc(self.created_at),
            updated_at=_ensure_utc(self.updated_at),
        )

    @classmethod
    def from_domain(cls, entity: NotificationThread) -> "NotificationThreadModel":
        return cls(
            id=entity.id,
            alert_id=entity.alert_id,
            run_id=entity.run_id,
            channel=entity.channel.value,
            chat_id=entity.chat_id,
            provider_message_id=entity.provider_message_id,
            current_phase=entity.current_phase.value if entity.current_phase else None,
            content_checksum=entity.content_checksum,
            created_at=entity.created_at,
            updated_at=entity.updated_at,
        )

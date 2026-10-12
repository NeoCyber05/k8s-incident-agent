from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Optional
import uuid


def compute_retry_at(
    now: datetime,
    attempt: int,
    base: float = 2.0,
    cap: float = 60.0,
    jitter: float = 0.0,
) -> datetime:
    """Calculate the next retry datetime using capped exponential backoff and jitter."""
    delay = min(cap, base * (2 ** max(0, attempt - 1))) + jitter
    delay = max(0.0, delay)
    return now + timedelta(seconds=delay)


def telegram_retry_after(now: datetime, retry_after_seconds: float) -> datetime:
    """Calculate next retry datetime given a provider-suggested retry_after seconds."""
    return now + timedelta(seconds=max(0.0, retry_after_seconds))


def compute_scheduled_retry(
    now: datetime,
    attempt: int,
    retry_after: Optional[float] = None,
    base: float = 2.0,
    cap: float = 60.0,
    jitter: float = 0.0,
) -> datetime:
    """Calculate next retry schedule, honoring provider retry_after override when larger."""
    calculated = compute_retry_at(now, attempt=attempt, base=base, cap=cap, jitter=jitter)
    if retry_after is not None:
        provider_target = telegram_retry_after(now, retry_after)
        return max(calculated, provider_target)
    return calculated


class NotificationChannel(str, Enum):
    TELEGRAM = "TELEGRAM"
    ONCALL = "ONCALL"


class NotificationState(str, Enum):
    PENDING = "PENDING"
    SENDING = "SENDING"
    SENT = "SENT"
    RETRYING = "RETRYING"
    FAILED = "FAILED"
    SUPERSEDED = "SUPERSEDED"


class NotificationPhase(str, Enum):
    INITIAL = "INITIAL"
    ENRICHMENT = "ENRICHMENT"
    RESOLVED = "RESOLVED"


class NotificationAttempt:
    def __init__(
        self,
        id: str,
        channel: NotificationChannel,
        alert_id: str,
        run_id: str,
        dedup_key: str,
        state: NotificationState,
        attempt: int = 1,
        provider_message_id: Optional[str] = None,
        last_error: Optional[str] = None,
        created_at: Optional[datetime] = None,
        updated_at: Optional[datetime] = None,
        claimed_at: Optional[datetime] = None,
        phase: NotificationPhase = NotificationPhase.INITIAL,
        source_revision: int = 1,
        available_at: Optional[datetime] = None,
        lease_expires_at: Optional[datetime] = None,
        claim_token: Optional[str] = None,
        claimed_by: Optional[str] = None,
    ):
        self.id = id
        self.channel = channel
        self.alert_id = alert_id
        self.run_id = run_id
        self.dedup_key = dedup_key
        self.state = state
        self.attempt = attempt
        self.provider_message_id = provider_message_id
        self.last_error = last_error
        now = datetime.now(timezone.utc)
        self.created_at = created_at or now
        self.updated_at = updated_at or now
        self.claimed_at = claimed_at
        self.phase = phase
        self.source_revision = source_revision
        self.available_at = available_at or self.created_at
        self.lease_expires_at = lease_expires_at
        self.claim_token = claim_token
        self.claimed_by = claimed_by

    @property
    def status(self) -> str:
        return self.state.value

    @classmethod
    def create(
        cls,
        channel: NotificationChannel,
        alert_id: str,
        run_id: str,
        template_version: str = "v1",
        phase: NotificationPhase = NotificationPhase.INITIAL,
        source_revision: int = 1,
    ) -> "NotificationAttempt":
        dedup_key = (
            f"{channel.value}:{alert_id}:{run_id}:{phase.value}:{source_revision}:{template_version}"
        )
        now = datetime.now(timezone.utc)
        return cls(
            id=str(uuid.uuid4()),
            channel=channel,
            alert_id=alert_id,
            run_id=run_id,
            dedup_key=dedup_key,
            state=NotificationState.PENDING,
            attempt=0,
            phase=phase,
            source_revision=source_revision,
            created_at=now,
            updated_at=now,
            available_at=now,
        )

    def mark_sent(self, provider_message_id: str) -> None:
        self.state = NotificationState.SENT
        self.attempt += 1
        self.provider_message_id = provider_message_id
        self.last_error = None
        self.claimed_at = None
        self.claim_token = None
        self.claimed_by = None
        self.lease_expires_at = None
        self.updated_at = datetime.now(timezone.utc)

    def mark_retrying(self, error: str, available_at: Optional[datetime] = None) -> None:
        self.state = NotificationState.RETRYING
        self.attempt += 1
        self.last_error = error
        if available_at is not None:
            self.available_at = available_at
        self.claimed_at = None
        self.claim_token = None
        self.claimed_by = None
        self.lease_expires_at = None
        self.updated_at = datetime.now(timezone.utc)

    def mark_failed(self, error: str) -> None:
        self.state = NotificationState.FAILED
        self.attempt += 1
        self.last_error = error
        self.claimed_at = None
        self.claim_token = None
        self.claimed_by = None
        self.lease_expires_at = None
        self.updated_at = datetime.now(timezone.utc)

    def mark_superseded(self) -> None:
        self.state = NotificationState.SUPERSEDED
        self.claimed_at = None
        self.claim_token = None
        self.claimed_by = None
        self.lease_expires_at = None
        self.updated_at = datetime.now(timezone.utc)


class NotificationThread:
    def __init__(
        self,
        id: str,
        alert_id: str,
        run_id: str,
        channel: NotificationChannel,
        chat_id: Optional[str] = None,
        provider_message_id: Optional[str] = None,
        current_phase: Optional[NotificationPhase] = None,
        content_checksum: Optional[str] = None,
        created_at: Optional[datetime] = None,
        updated_at: Optional[datetime] = None,
    ):
        now = datetime.now(timezone.utc)
        self.id = id
        self.alert_id = alert_id
        self.run_id = run_id
        self.channel = channel
        self.chat_id = chat_id
        self.provider_message_id = provider_message_id
        self.current_phase = current_phase
        self.content_checksum = content_checksum
        self.created_at = created_at or now
        self.updated_at = updated_at or now

    @classmethod
    def create(
        cls,
        alert_id: str,
        run_id: str,
        channel: NotificationChannel = NotificationChannel.TELEGRAM,
    ) -> "NotificationThread":
        now = datetime.now(timezone.utc)
        return cls(
            id=str(uuid.uuid4()),
            alert_id=alert_id,
            run_id=run_id,
            channel=channel,
            created_at=now,
            updated_at=now,
        )

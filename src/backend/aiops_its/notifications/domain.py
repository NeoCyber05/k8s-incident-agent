from datetime import datetime, timezone
from enum import Enum
from typing import Optional
import uuid


class NotificationChannel(str, Enum):
    TELEGRAM = "TELEGRAM"
    ONCALL = "ONCALL"


class NotificationState(str, Enum):
    PENDING = "PENDING"
    SENDING = "SENDING"
    SENT = "SENT"
    RETRYING = "RETRYING"
    FAILED = "FAILED"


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
        self.created_at = created_at or datetime.now(timezone.utc)
        self.updated_at = updated_at or datetime.now(timezone.utc)
        self.claimed_at = claimed_at

    @classmethod
    def create(cls, channel: NotificationChannel, alert_id: str, run_id: str, template_version: str = "v1") -> "NotificationAttempt":
        dedup_key = f"{channel.value}:{alert_id}:{run_id}:{template_version}"
        return cls(
            id=str(uuid.uuid4()),
            channel=channel,
            alert_id=alert_id,
            run_id=run_id,
            dedup_key=dedup_key,
            state=NotificationState.PENDING,
            attempt=0,
        )

    def mark_sent(self, provider_message_id: str) -> None:
        self.state = NotificationState.SENT
        self.attempt += 1
        self.provider_message_id = provider_message_id
        self.claimed_at = None
        self.updated_at = datetime.now(timezone.utc)

    def mark_retrying(self, error: str) -> None:
        self.state = NotificationState.RETRYING
        self.attempt += 1
        self.last_error = error
        self.claimed_at = None
        self.updated_at = datetime.now(timezone.utc)

    def mark_failed(self, error: str) -> None:
        self.state = NotificationState.FAILED
        self.attempt += 1
        self.last_error = error
        self.claimed_at = None
        self.updated_at = datetime.now(timezone.utc)

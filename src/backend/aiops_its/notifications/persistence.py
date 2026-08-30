from datetime import datetime, timezone
from typing import Optional
from sqlalchemy import DateTime, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from aiops_its.notifications.domain import NotificationAttempt, NotificationChannel, NotificationState
from aiops_its.platform_kernel.database import Base


class NotificationAttemptModel(Base):
    __tablename__ = "notification_attempt"
    __table_args__ = (
        UniqueConstraint("dedup_key", name="uq_notification_attempt_dedup_key"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    channel: Mapped[str] = mapped_column(String(32), nullable=False)
    alert_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    run_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    dedup_key: Mapped[str] = mapped_column(String(256), nullable=False, unique=True, index=True)
    state: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    attempt: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    provider_message_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    last_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )
    claimed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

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
            created_at=self.created_at,
            updated_at=self.updated_at,
            claimed_at=self.claimed_at,
        )

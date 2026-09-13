from datetime import datetime, timezone
from typing import Optional
from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from aiops_its.notifications.domain import (
    NotificationAttempt,
    NotificationChannel,
    NotificationPhase,
    NotificationState,
    NotificationThread,
)
from aiops_its.platform_kernel.database import Base


def _ensure_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


class NotificationAttemptModel(Base):
    __tablename__ = "notification_attempt"
    __table_args__ = (
        UniqueConstraint("dedup_key", name="uq_notification_attempt_dedup_key"),
        Index(
            "ix_notification_attempt_due",
            "available_at",
            "created_at",
            "id",
            postgresql_where=text("state IN ('PENDING', 'RETRYING')"),
            sqlite_where=text("state IN ('PENDING', 'RETRYING')"),
        ),
        Index(
            "ix_notification_attempt_expired_lease",
            "lease_expires_at",
            postgresql_where=text("state = 'SENDING'"),
            sqlite_where=text("state = 'SENDING'"),
        ),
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
    phase: Mapped[str] = mapped_column(
        String(32), nullable=False, default=NotificationPhase.INITIAL.value
    )
    source_revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    available_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )
    lease_expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    claim_token: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    claimed_by: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)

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


class NotificationThreadModel(Base):
    __tablename__ = "notification_thread"
    __table_args__ = (
        UniqueConstraint("run_id", "channel", name="uq_notification_thread_run_channel"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    alert_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("alert_record.id"), nullable=False, index=True
    )
    run_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("rca_run.id"), nullable=False, index=True
    )
    channel: Mapped[str] = mapped_column(String(32), nullable=False)
    chat_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    provider_message_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    current_phase: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    content_checksum: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )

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

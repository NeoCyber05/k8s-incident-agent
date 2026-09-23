"""SQLAlchemy persistence models for Telegram action cards and callbacks."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
import secrets
import uuid

import sqlalchemy as sa
from sqlalchemy import BigInteger, DateTime, ForeignKey, Index, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from aiops_its.platform_kernel.database import Base
import aiops_its.actions.models  # noqa: F401
import aiops_its.chat_sessions.persistence  # noqa: F401


def _generate_callback_token_id() -> str:
    """Generate a 128-bit random base64url string (22 characters)."""
    return secrets.token_urlsafe(16)


class CallbackIntent(str, Enum):
    VIEW_DETAIL = "VIEW_DETAIL"
    APPROVE_BEGIN = "APPROVE_BEGIN"
    APPROVE_CONFIRM = "APPROVE_CONFIRM"
    APPROVE_CANCEL = "APPROVE_CANCEL"
    REJECT_BEGIN = "REJECT_BEGIN"
    REJECT_REASON = "REJECT_REASON"


class TelegramActionCardModel(Base):
    __tablename__ = "telegram_action_card"
    __table_args__ = (
        UniqueConstraint("action_request_id", "chat_id", name="uq_telegram_action_card_action_chat"),
        Index("ix_telegram_action_card_due", "delivery_state", "available_at", "lease_expires_at"),
        Index("ix_telegram_action_card_action_request", "action_request_id"),
        Index("ix_telegram_action_card_chat_id", "chat_id"),
    )

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
    )
    action_request_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("action_request.id", ondelete="CASCADE"),
        nullable=False,
    )
    session_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("chat_session.id", ondelete="SET NULL"),
        nullable=True,
    )
    chat_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    message_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    reply_to_message_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    desired_action_lock_version: Mapped[int] = mapped_column(Integer, nullable=False)
    rendered_action_lock_version: Mapped[int] = mapped_column(
        Integer,
        server_default="-1",
        default=-1,
        nullable=False,
    )
    rendered_state: Mapped[str | None] = mapped_column(String(32), nullable=True)
    delivery_state: Mapped[str] = mapped_column(
        String(16),
        server_default="PENDING",
        default="PENDING",
        nullable=False,
    )
    available_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=sa.func.now(),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    claim_token: Mapped[str | None] = mapped_column(String(64), nullable=True)
    claimed_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    attempt_count: Mapped[int] = mapped_column(
        Integer,
        server_default="0",
        default=0,
        nullable=False,
    )
    last_error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_error_message: Mapped[str | None] = mapped_column(String(512), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=sa.func.now(),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=sa.func.now(),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
        nullable=False,
    )


class TelegramActionCallbackModel(Base):
    __tablename__ = "telegram_action_callback"
    __table_args__ = (
        Index("ix_telegram_action_callback_card_id", "card_id"),
        Index("ix_telegram_action_callback_expires_at", "expires_at"),
    )

    id: Mapped[str] = mapped_column(
        String(22),
        primary_key=True,
        default=_generate_callback_token_id,
    )
    card_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("telegram_action_card.id", ondelete="CASCADE"),
        nullable=False,
    )
    intent: Mapped[str] = mapped_column(String(32), nullable=False)
    bound_user_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    reason_code: Mapped[str | None] = mapped_column(String(32), nullable=True)
    prompt_message_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    action_fingerprint_snapshot: Mapped[str] = mapped_column(String(64), nullable=False)
    card_message_id_snapshot: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=sa.func.now(),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

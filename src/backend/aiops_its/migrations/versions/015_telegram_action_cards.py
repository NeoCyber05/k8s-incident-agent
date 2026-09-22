"""Add telegram action cards and callback tokens.

Revision ID: 015_telegram_action_cards
Revises: 014_chat_sessions
Create Date: 2026-09-22
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "015_telegram_action_cards"
down_revision: Union[str, None] = "014_chat_sessions"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # -------------------------------------------------------------------------
    # 1. Create telegram_action_card table
    # -------------------------------------------------------------------------
    op.create_table(
        "telegram_action_card",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "action_request_id",
            sa.String(64),
            sa.ForeignKey("action_request.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "session_id",
            sa.String(36),
            sa.ForeignKey("chat_session.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("chat_id", sa.BigInteger(), nullable=False),
        sa.Column("message_id", sa.BigInteger(), nullable=True),
        sa.Column("reply_to_message_id", sa.BigInteger(), nullable=True),
        sa.Column("desired_action_lock_version", sa.Integer(), nullable=False),
        sa.Column("rendered_action_lock_version", sa.Integer(), server_default="-1", nullable=False),
        sa.Column("rendered_state", sa.String(32), nullable=True),
        sa.Column("delivery_state", sa.String(16), server_default="PENDING", nullable=False),
        sa.Column("available_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("claim_token", sa.String(64), nullable=True),
        sa.Column("claimed_by", sa.String(128), nullable=True),
        sa.Column("attempt_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("last_error_code", sa.String(64), nullable=True),
        sa.Column("last_error_message", sa.String(512), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("action_request_id", "chat_id", name="uq_telegram_action_card_action_chat"),
    )

    op.create_index(
        "ix_telegram_action_card_due",
        "telegram_action_card",
        ["delivery_state", "available_at", "lease_expires_at"],
        unique=False,
    )
    op.create_index(
        "ix_telegram_action_card_action_request",
        "telegram_action_card",
        ["action_request_id"],
        unique=False,
    )
    op.create_index(
        "ix_telegram_action_card_chat_id",
        "telegram_action_card",
        ["chat_id"],
        unique=False,
    )

    # -------------------------------------------------------------------------
    # 2. Create telegram_action_callback table
    # -------------------------------------------------------------------------
    op.create_table(
        "telegram_action_callback",
        sa.Column("id", sa.String(22), primary_key=True),
        sa.Column(
            "card_id",
            sa.String(36),
            sa.ForeignKey("telegram_action_card.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("intent", sa.String(32), nullable=False),
        sa.Column("bound_user_id", sa.BigInteger(), nullable=True),
        sa.Column("reason_code", sa.String(32), nullable=True),
        sa.Column("prompt_message_id", sa.BigInteger(), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("action_fingerprint_snapshot", sa.String(64), nullable=False),
        sa.Column("card_message_id_snapshot", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )

    op.create_index(
        "ix_telegram_action_callback_card_id",
        "telegram_action_callback",
        ["card_id"],
        unique=False,
    )
    op.create_index(
        "ix_telegram_action_callback_expires_at",
        "telegram_action_callback",
        ["expires_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_table("telegram_action_callback")
    op.drop_table("telegram_action_card")

"""Add durable Telegram two-way chat storage.

Revision ID: 009_telegram_two_way_chat
Revises: 008_rca_trace_events
Create Date: 2026-09-10
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "009_telegram_two_way_chat"
down_revision: Union[str, None] = "008_rca_trace_events"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "telegram_chat_update",
        sa.Column("update_id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("message_id", sa.BigInteger(), nullable=False),
        sa.Column("chat_id", sa.BigInteger(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("username", sa.String(length=128), nullable=True),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("state", sa.String(length=24), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("run_id", sa.String(length=64), nullable=True),
        sa.Column("last_error_code", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("update_id"),
    )
    op.create_index("ix_telegram_chat_update_chat_id", "telegram_chat_update", ["chat_id"])
    op.create_index("ix_telegram_chat_update_user_id", "telegram_chat_update", ["user_id"])
    op.create_index("ix_telegram_chat_update_state", "telegram_chat_update", ["state"])
    op.create_index("ix_telegram_chat_update_claimed_at", "telegram_chat_update", ["claimed_at"])
    op.create_index(
        "ix_telegram_update_claim", "telegram_chat_update", ["state", "available_at", "update_id"]
    )

    op.create_table(
        "telegram_chat_message",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("chat_id", sa.BigInteger(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("role", sa.String(length=16), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("source_update_id", sa.BigInteger(), nullable=True),
        sa.Column("run_id", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_telegram_message_conversation",
        "telegram_chat_message",
        ["chat_id", "user_id", "created_at"],
    )

    op.create_table(
        "telegram_tool_message",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("update_id", sa.BigInteger(), nullable=False),
        sa.Column("tool_call_id", sa.String(length=128), nullable=False),
        sa.Column("telegram_message_id", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("update_id", "tool_call_id", name="uq_telegram_tool_message_call"),
    )


def downgrade() -> None:
    op.drop_table("telegram_tool_message")
    op.drop_index("ix_telegram_message_conversation", table_name="telegram_chat_message")
    op.drop_table("telegram_chat_message")
    op.drop_index("ix_telegram_update_claim", table_name="telegram_chat_update")
    op.drop_index("ix_telegram_chat_update_claimed_at", table_name="telegram_chat_update")
    op.drop_index("ix_telegram_chat_update_state", table_name="telegram_chat_update")
    op.drop_index("ix_telegram_chat_update_user_id", table_name="telegram_chat_update")
    op.drop_index("ix_telegram_chat_update_chat_id", table_name="telegram_chat_update")
    op.drop_table("telegram_chat_update")

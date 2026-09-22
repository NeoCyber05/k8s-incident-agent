"""Add telegram_chat_target table for durable target selection.

Revision ID: 013_telegram_target_selection
Revises: 012_durable_scenario_sessions
Create Date: 2026-09-14
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "013_telegram_target_selection"
down_revision: Union[str, None] = "012_durable_scenario_sessions"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "telegram_chat_target",
        sa.Column("chat_id", sa.BigInteger(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("target_id", sa.String(length=128), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("chat_id", "user_id"),
    )
    op.create_index(
        "ix_telegram_chat_target_lookup",
        "telegram_chat_target",
        ["chat_id", "user_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_telegram_chat_target_lookup", table_name="telegram_chat_target")
    op.drop_table("telegram_chat_target")

"""Allow Telegram callback updates, which carry no text.

014_chat_sessions added callback columns to telegram_chat_update but left
``text`` NOT NULL, so every inline-button press failed to enqueue.

Revision ID: 019_tg_callback_text_nullable
Revises: 018_rca_trace_event
Create Date: 2026-10-01
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "019_tg_callback_text_nullable"
down_revision: Union[str, None] = "018_rca_trace_event"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("telegram_chat_update") as batch_op:
        batch_op.alter_column("text", existing_type=sa.Text(), nullable=True)


def downgrade() -> None:
    op.execute("DELETE FROM telegram_chat_update WHERE text IS NULL")
    with op.batch_alter_table("telegram_chat_update") as batch_op:
        batch_op.alter_column("text", existing_type=sa.Text(), nullable=False)

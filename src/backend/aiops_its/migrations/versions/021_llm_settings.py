"""Operator-editable LLM connection (AI gateway model + encrypted API key).

Revision ID: 021_llm_settings
Revises: 020_its_inventory
Create Date: 2026-10-07
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "021_llm_settings"
down_revision: Union[str, None] = "020_its_inventory"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "llm_settings",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("revision", sa.BigInteger(), nullable=False),
        sa.Column("provider", sa.String(32), nullable=False),
        sa.Column("base_url", sa.String(512), nullable=True),
        sa.Column("model", sa.String(256), nullable=False),
        sa.Column("timeout_seconds", sa.Float(), nullable=False),
        sa.Column("encrypted_api_key", sa.JSON(), nullable=True),
        sa.Column("api_key_hint", sa.String(16), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("llm_settings")

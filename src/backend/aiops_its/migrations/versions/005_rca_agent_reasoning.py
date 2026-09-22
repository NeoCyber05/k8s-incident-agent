"""Persist agent reasoning thoughts and tool calls in rca_report.

Revision ID: 005_rca_agent_reasoning
Revises: 004_log_profile_evidence
Create Date: 2026-09-04
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "005_rca_agent_reasoning"
down_revision: Union[str, None] = "004_log_profile_evidence"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "rca_report",
        sa.Column("agent_thoughts", sa.JSON(), nullable=True, server_default=sa.text("'[]'")),
    )
    op.add_column(
        "rca_report",
        sa.Column("tool_calls", sa.JSON(), nullable=True, server_default=sa.text("'[]'")),
    )


def downgrade() -> None:
    op.drop_column("rca_report", "tool_calls")
    op.drop_column("rca_report", "agent_thoughts")

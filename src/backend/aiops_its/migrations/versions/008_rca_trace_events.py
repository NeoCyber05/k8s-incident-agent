"""Persist ordered RCA trace events.

Revision ID: 008_rca_trace_events
Revises: 007_integration_control_plane
Create Date: 2026-09-06
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "008_rca_trace_events"
down_revision: Union[str, None] = "007_integration_control_plane"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "rca_report",
        sa.Column("trace_events", sa.JSON(), nullable=True, server_default=sa.text("'[]'")),
    )


def downgrade() -> None:
    op.drop_column("rca_report", "trace_events")

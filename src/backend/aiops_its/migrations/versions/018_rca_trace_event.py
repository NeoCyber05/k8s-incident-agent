"""Live RCA trace events.

Revision ID: 018_rca_trace_event
Revises: 017_lab_manual_investigation
Create Date: 2026-09-28
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "018_rca_trace_event"
down_revision: Union[str, None] = "017_lab_manual_investigation"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "rca_trace_event",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("run_id", sa.String(64), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("run_id", "sequence", name="uq_rca_trace_event_run_sequence"),
    )
    op.create_index("ix_rca_trace_event_run", "rca_trace_event", ["run_id", "sequence"])


def downgrade() -> None:
    op.drop_index("ix_rca_trace_event_run", table_name="rca_trace_event")
    op.drop_table("rca_trace_event")

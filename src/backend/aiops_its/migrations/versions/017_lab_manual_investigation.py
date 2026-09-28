"""Add manual investigation hold fields to lab runs.

Revision ID: 017_lab_manual_investigation
Revises: 016_incident_activity
Create Date: 2026-09-28
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "017_lab_manual_investigation"
down_revision: Union[str, None] = "016_incident_activity"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "lab_run",
        sa.Column("manual_investigation", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column(
        "lab_run",
        sa.Column("manual_hold_seconds", sa.Integer(), nullable=False, server_default="3600"),
    )
    op.add_column(
        "lab_run",
        sa.Column("recovery_requested", sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade() -> None:
    op.drop_column("lab_run", "recovery_requested")
    op.drop_column("lab_run", "manual_hold_seconds")
    op.drop_column("lab_run", "manual_investigation")

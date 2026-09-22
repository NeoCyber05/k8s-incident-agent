"""Add durable scenario session columns to lab_run table.

Revision ID: 012_durable_scenario_sessions
Revises: 011_durable_alert_work_queue
Create Date: 2026-09-14
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "012_durable_scenario_sessions"
down_revision: Union[str, None] = "011_durable_alert_work_queue"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "lab_run",
        sa.Column("mutation_attempted", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    bind = op.get_bind()
    if bind.dialect.name == "sqlite":
        with op.batch_alter_table("lab_run") as batch_op:
            batch_op.alter_column("mutation_attempted", server_default=None)
    else:
        op.alter_column("lab_run", "mutation_attempted", server_default=None)

    op.add_column(
        "lab_run",
        sa.Column("target_generation", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "lab_run",
        sa.Column("runtime_session_id", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "lab_run",
        sa.Column("lease_name", sa.String(length=128), nullable=True),
    )
    op.add_column(
        "lab_run",
        sa.Column("mutation_receipt_name", sa.String(length=128), nullable=True),
    )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "sqlite":
        with op.batch_alter_table("lab_run") as batch_op:
            batch_op.drop_column("mutation_receipt_name")
            batch_op.drop_column("lease_name")
            batch_op.drop_column("runtime_session_id")
            batch_op.drop_column("target_generation")
            batch_op.drop_column("mutation_attempted")
    else:
        op.drop_column("lab_run", "mutation_receipt_name")
        op.drop_column("lab_run", "lease_name")
        op.drop_column("lab_run", "runtime_session_id")
        op.drop_column("lab_run", "target_generation")
        op.drop_column("lab_run", "mutation_attempted")

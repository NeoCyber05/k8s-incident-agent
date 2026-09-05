"""Add durable AIOpsLab run lifecycle.

Revision ID: 006_lab_runs
Revises: 005_rca_agent_reasoning
Create Date: 2026-09-04
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "006_lab_runs"
down_revision: Union[str, None] = "005_rca_agent_reasoning"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "lab_run",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("suite_id", sa.String(length=128), nullable=False),
        sa.Column("scenario_id", sa.String(length=128), nullable=False),
        sa.Column("application_id", sa.String(length=128), nullable=False),
        sa.Column("problem_id", sa.String(length=256), nullable=False),
        sa.Column("namespace", sa.String(length=128), nullable=False),
        sa.Column("telemetry_source", sa.String(length=128), nullable=False),
        sa.Column("environment", sa.String(length=64), nullable=False),
        sa.Column("execution_mode", sa.String(length=32), nullable=False),
        sa.Column("baseline_timeout_seconds", sa.Integer(), nullable=False, server_default="300"),
        sa.Column("alert_timeout_seconds", sa.Integer(), nullable=False, server_default="300"),
        sa.Column("recovery_timeout_seconds", sa.Integer(), nullable=False, server_default="300"),
        sa.Column("state", sa.String(length=32), nullable=False),
        sa.Column("recovery_status", sa.String(length=32), nullable=False),
        sa.Column("fault_injected", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("pending_terminal_state", sa.String(length=32), nullable=True),
        sa.Column("runtime_run_id", sa.String(length=64), nullable=True),
        sa.Column("alert_id", sa.String(length=64), nullable=True),
        sa.Column("rca_run_id", sa.String(length=64), nullable=True),
        sa.Column("failure_code", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("transitions", sa.JSON(), nullable=False),
    )
    op.create_index("ix_lab_run_state", "lab_run", ["state"])
    op.create_index("ix_lab_run_alert_id", "lab_run", ["alert_id"])
    op.create_index("ix_lab_run_claim", "lab_run", ["state", "claimed_at", "created_at"])
    op.create_index(
        "ix_lab_run_scope",
        "lab_run",
        ["telemetry_source", "application_id", "namespace", "state"],
    )


def downgrade() -> None:
    op.drop_table("lab_run")

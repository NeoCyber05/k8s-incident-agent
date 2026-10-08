"""ITS smart alerting durable state + evidence snapshots (Task 7).

Revision ID: 022_smart_alerting
Revises: 021_llm_settings
Create Date: 2026-10-07
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "022_smart_alerting"
down_revision: Union[str, None] = "021_llm_settings"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "smart_monitor_state",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("source_id", sa.String(length=128), nullable=False),
        sa.Column("segment", sa.String(length=64), nullable=False),
        sa.Column("environment", sa.String(length=64), nullable=False),
        sa.Column("application_id", sa.String(length=128), nullable=False),
        sa.Column("monitor_id", sa.String(length=128), nullable=False),
        sa.Column("entity_id", sa.String(length=128), nullable=False),
        sa.Column("metric", sa.String(length=128), nullable=True),
        sa.Column("labels", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
        sa.Column("config_version", sa.String(length=64), nullable=True),
        sa.Column("model_version", sa.String(length=64), nullable=True),
        sa.Column("mode", sa.String(length=16), nullable=True),
        sa.Column("phase", sa.String(length=32), nullable=True),
        sa.Column("anomalous_streak", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("normal_streak", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_evaluated_at", sa.Float(precision=53), nullable=True),
        sa.Column("phase_changed_at", sa.Float(precision=53), nullable=True),
        sa.Column("revision", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_observation_id", sa.String(length=64), nullable=True),
        sa.Column("disposed", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("last_result", sa.JSON(), nullable=True),
        sa.Column("next_due_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("claim_token", sa.String(length=64), nullable=True),
        sa.Column("claimed_by", sa.String(length=128), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("latest_evidence_snapshot_id", sa.String(length=64), nullable=True),
        sa.Column("latest_evidence_evaluated_at", sa.Float(precision=53), nullable=True),
        sa.Column("next_snapshot_sequence", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("disposed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "source_id",
            "segment",
            "environment",
            "application_id",
            "monitor_id",
            "entity_id",
            name="uq_smart_monitor_state_identity",
        ),
    )
    op.create_index(
        "ix_smart_monitor_state_lease",
        "smart_monitor_state",
        ["lease_expires_at"],
        unique=False,
    )
    op.create_index(
        "ix_smart_monitor_state_exportable",
        "smart_monitor_state",
        ["phase", "mode", "disposed"],
        unique=False,
    )

    op.create_table(
        "smart_monitor_snapshot",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("state_id", sa.String(length=64), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("phase", sa.String(length=32), nullable=False),
        sa.Column("evaluated_at", sa.Float(precision=53), nullable=False),
        sa.Column("result", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["state_id"], ["smart_monitor_state.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("state_id", "sequence", name="uq_smart_monitor_snapshot_identity_sequence"),
    )
    op.create_index(
        "ix_smart_monitor_snapshot_lookup",
        "smart_monitor_snapshot",
        ["state_id", "evaluated_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_smart_monitor_snapshot_lookup", table_name="smart_monitor_snapshot")
    op.drop_table("smart_monitor_snapshot")

    op.drop_index("ix_smart_monitor_state_exportable", table_name="smart_monitor_state")
    op.drop_index("ix_smart_monitor_state_lease", table_name="smart_monitor_state")
    op.drop_table("smart_monitor_state")

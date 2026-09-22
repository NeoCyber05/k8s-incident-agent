"""Add durable action control-plane storage.

Revision ID: 010_action_control_plane
Revises: 009_telegram_two_way_chat
Create Date: 2026-09-10
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "010_action_control_plane"
down_revision: Union[str, None] = "009_telegram_two_way_chat"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "action_request",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("idempotency_key", sa.String(length=256), nullable=False),
        sa.Column("action_name", sa.String(length=128), nullable=False),
        sa.Column("action_version", sa.String(length=32), nullable=False),
        sa.Column("fingerprint", sa.String(length=64), nullable=False),
        sa.Column("state", sa.String(length=32), nullable=False),
        sa.Column("lock_version", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("target_cluster", sa.String(length=128), nullable=False),
        sa.Column("target_namespace", sa.String(length=128), nullable=False),
        sa.Column("target_resource_kind", sa.String(length=64), nullable=False),
        sa.Column("target_resource_name", sa.String(length=253), nullable=False),
        sa.Column("target_resource_uid", sa.String(length=128), nullable=True),
        sa.Column("target_summary", sa.Text(), nullable=False),
        sa.Column("source", sa.String(length=64), nullable=False),
        sa.Column("source_correlation_ids", sa.JSON(), nullable=False),
        sa.Column("arguments", sa.JSON(), nullable=False),
        sa.Column("preconditions", sa.JSON(), nullable=False),
        sa.Column("transitions", sa.JSON(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("expected_impact", sa.Text(), nullable=False),
        sa.Column("blast_radius", sa.Text(), nullable=False),
        sa.Column("planned_verification", sa.Text(), nullable=False),
        sa.Column("rollback_guidance", sa.Text(), nullable=False),
        sa.Column("risk", sa.String(length=16), nullable=False),
        sa.Column("failure_code", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("idempotency_key", name="uq_action_request_idempotency_key"),
    )
    op.create_index("ix_action_request_state", "action_request", ["state"])
    op.create_index(
        "ix_action_request_claim",
        "action_request",
        ["state", "claimed_at", "created_at"],
    )

    op.create_table(
        "action_approval",
        sa.Column("action_request_id", sa.String(length=64), nullable=False),
        sa.Column("actor_id", sa.String(length=128), nullable=False),
        sa.Column("decision", sa.String(length=16), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("fingerprint", sa.String(length=64), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["action_request_id"], ["action_request.id"]),
        sa.PrimaryKeyConstraint("action_request_id"),
        sa.UniqueConstraint("action_request_id", name="uq_action_approval_request_id"),
    )

    op.create_table(
        "action_execution",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("action_request_id", sa.String(length=64), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("worker_id", sa.String(length=128), nullable=True),
        sa.Column("executor", sa.String(length=64), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("redacted_output", sa.JSON(), nullable=True),
        sa.Column("failure_code", sa.String(length=64), nullable=True),
        sa.Column("resource_version_before", sa.String(length=128), nullable=True),
        sa.Column("resource_version_after", sa.String(length=128), nullable=True),
        sa.Column("verification_evidence", sa.JSON(), nullable=True),
        sa.ForeignKeyConstraint(["action_request_id"], ["action_request.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "action_request_id", "attempt", name="uq_action_execution_request_attempt"
        ),
    )

    op.create_table(
        "action_audit_event",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("action_request_id", sa.String(length=64), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["action_request_id"], ["action_request.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_action_audit_event_request_sequence",
        "action_audit_event",
        ["action_request_id", "sequence"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_action_audit_event_request_sequence", table_name="action_audit_event"
    )
    op.drop_table("action_audit_event")
    op.drop_table("action_execution")
    op.drop_table("action_approval")
    op.drop_index("ix_action_request_claim", table_name="action_request")
    op.drop_index("ix_action_request_state", table_name="action_request")
    op.drop_table("action_request")

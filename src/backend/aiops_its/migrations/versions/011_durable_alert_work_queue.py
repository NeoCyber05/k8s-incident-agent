"""Add durable alert work queue and progressive notification schema.

Revision ID: 011_durable_alert_work_queue
Revises: 010_action_control_plane
Create Date: 2026-09-13
"""

from __future__ import annotations

import json
from typing import Any, Sequence, Union

from alembic import op
import sqlalchemy as sa

from aiops_its.alerts.domain import compute_alert_content_hash


revision: str = "011_durable_alert_work_queue"
down_revision: Union[str, None] = "010_action_control_plane"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _parse_json_object(raw: Any) -> dict[str, Any]:
    """Normalize DB JSON payloads (dict or encoded string) for hashing."""
    if raw is None:
        return {}
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, (bytes, bytearray)):
        raw = raw.decode("utf-8")
    if isinstance(raw, str):
        if not raw.strip():
            return {}
        loaded = json.loads(raw)
        return loaded if isinstance(loaded, dict) else {}
    return {}


def upgrade() -> None:
    op.add_column(
        "alert_record",
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "alert_record",
        sa.Column("content_hash", sa.String(length=64), nullable=True),
    )

    connection = op.get_bind()
    rows = connection.execute(
        sa.text(
            """
            SELECT id, severity, service, environment, labels, annotations, received_at
            FROM alert_record
            """
        )
    ).mappings()
    for row in rows:
        connection.execute(
            sa.text(
                """
                UPDATE alert_record
                SET last_seen_at = :last_seen_at,
                    content_hash = :content_hash
                WHERE id = :id
                """
            ),
            {
                "id": row["id"],
                "last_seen_at": row["received_at"],
                "content_hash": compute_alert_content_hash(
                    severity=row["severity"],
                    service=row["service"],
                    environment=row["environment"],
                    labels=_parse_json_object(row["labels"]),
                    annotations=_parse_json_object(row["annotations"]),
                ),
            },
        )

    op.alter_column("alert_record", "last_seen_at", nullable=False)
    op.alter_column("alert_record", "content_hash", nullable=False)

    op.add_column(
        "rca_run",
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "rca_run",
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "rca_run",
        sa.Column("claim_token", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "rca_run",
        sa.Column("claimed_by", sa.String(length=128), nullable=True),
    )
    op.add_column(
        "rca_run",
        sa.Column("attempt", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "rca_run",
        sa.Column("last_error", sa.Text(), nullable=True),
    )
    op.add_column(
        "rca_run",
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
    )
    connection.execute(
        sa.text(
            """
            UPDATE rca_run
            SET available_at = started_at,
                updated_at = started_at
            """
        )
    )
    op.alter_column("rca_run", "available_at", nullable=False)
    op.alter_column("rca_run", "updated_at", nullable=False)

    op.add_column(
        "notification_attempt",
        sa.Column("phase", sa.String(length=32), nullable=True),
    )
    op.add_column(
        "notification_attempt",
        sa.Column("source_revision", sa.Integer(), nullable=True),
    )
    op.add_column(
        "notification_attempt",
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "notification_attempt",
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "notification_attempt",
        sa.Column("claim_token", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "notification_attempt",
        sa.Column("claimed_by", sa.String(length=128), nullable=True),
    )
    connection.execute(
        sa.text(
            """
            UPDATE notification_attempt
            SET phase = 'ENRICHMENT',
                source_revision = 1,
                available_at = created_at
            """
        )
    )
    op.alter_column("notification_attempt", "phase", nullable=False)
    op.alter_column("notification_attempt", "source_revision", nullable=False)
    op.alter_column("notification_attempt", "available_at", nullable=False)

    op.create_table(
        "notification_thread",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("alert_id", sa.String(length=64), nullable=False),
        sa.Column("run_id", sa.String(length=64), nullable=False),
        sa.Column("channel", sa.String(length=32), nullable=False),
        sa.Column("chat_id", sa.String(length=128), nullable=True),
        sa.Column("provider_message_id", sa.String(length=128), nullable=True),
        sa.Column("current_phase", sa.String(length=32), nullable=True),
        sa.Column("content_checksum", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["alert_id"], ["alert_record.id"]),
        sa.ForeignKeyConstraint(["run_id"], ["rca_run.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("run_id", "channel", name="uq_notification_thread_run_channel"),
    )
    op.create_index("ix_notification_thread_alert_id", "notification_thread", ["alert_id"])
    op.create_index("ix_notification_thread_run_id", "notification_thread", ["run_id"])

    op.create_index(
        "ix_rca_run_due",
        "rca_run",
        ["available_at", "started_at", "id"],
        postgresql_where=sa.text("state = 'QUEUED'"),
        sqlite_where=sa.text("state = 'QUEUED'"),
    )
    op.create_index(
        "ix_rca_run_expired_lease",
        "rca_run",
        ["lease_expires_at"],
        postgresql_where=sa.text("state IN ('COLLECTING_CONTEXT', 'ANALYZING')"),
        sqlite_where=sa.text("state IN ('COLLECTING_CONTEXT', 'ANALYZING')"),
    )
    op.create_index(
        "ix_notification_attempt_due",
        "notification_attempt",
        ["available_at", "created_at", "id"],
        postgresql_where=sa.text("state IN ('PENDING', 'RETRYING')"),
        sqlite_where=sa.text("state IN ('PENDING', 'RETRYING')"),
    )
    op.create_index(
        "ix_notification_attempt_expired_lease",
        "notification_attempt",
        ["lease_expires_at"],
        postgresql_where=sa.text("state = 'SENDING'"),
        sqlite_where=sa.text("state = 'SENDING'"),
    )


def downgrade() -> None:
    op.drop_index(
        "ix_notification_attempt_expired_lease",
        table_name="notification_attempt",
    )
    op.drop_index("ix_notification_attempt_due", table_name="notification_attempt")
    op.drop_index("ix_rca_run_expired_lease", table_name="rca_run")
    op.drop_index("ix_rca_run_due", table_name="rca_run")

    op.drop_index("ix_notification_thread_run_id", table_name="notification_thread")
    op.drop_index("ix_notification_thread_alert_id", table_name="notification_thread")
    op.drop_table("notification_thread")

    op.drop_column("notification_attempt", "claimed_by")
    op.drop_column("notification_attempt", "claim_token")
    op.drop_column("notification_attempt", "lease_expires_at")
    op.drop_column("notification_attempt", "available_at")
    op.drop_column("notification_attempt", "source_revision")
    op.drop_column("notification_attempt", "phase")

    op.drop_column("rca_run", "updated_at")
    op.drop_column("rca_run", "last_error")
    op.drop_column("rca_run", "attempt")
    op.drop_column("rca_run", "claimed_by")
    op.drop_column("rca_run", "claim_token")
    op.drop_column("rca_run", "lease_expires_at")
    op.drop_column("rca_run", "available_at")

    op.drop_column("alert_record", "content_hash")
    op.drop_column("alert_record", "last_seen_at")

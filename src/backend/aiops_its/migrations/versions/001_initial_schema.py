"""Initial schema for aiops-its Alert-to-RCA-to-Telegram

Revision ID: 001_initial_schema
Revises: 
Create Date: 2026-08-26 12:00:00.000000

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = "001_initial_schema"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1. outbox_event
    op.create_table(
        "outbox_event",
        sa.Column("event_id", sa.String(length=64), primary_key=True),
        sa.Column("topic", sa.String(length=128), nullable=False),
        sa.Column("partition_key", sa.String(length=256), nullable=False),
        sa.Column("payload", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_error", sa.Text(), nullable=True),
    )
    op.create_index("ix_outbox_event_topic", "outbox_event", ["topic"])
    op.create_index("ix_outbox_event_published_at", "outbox_event", ["published_at"])

    # 2. inbox_event
    op.create_table(
        "inbox_event",
        sa.Column("consumer", sa.String(length=128), primary_key=True),
        sa.Column("event_id", sa.String(length=64), primary_key=True),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=False),
    )

    # 3. alert_record
    op.create_table(
        "alert_record",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("fingerprint", sa.String(length=128), nullable=False),
        sa.Column("alert_name", sa.String(length=128), nullable=False),
        sa.Column("service", sa.String(length=128), nullable=False),
        sa.Column("environment", sa.String(length=64), nullable=False),
        sa.Column("severity", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("labels", sa.JSON(), nullable=False),
        sa.Column("annotations", sa.JSON(), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
    )
    op.create_index("ix_alert_record_fingerprint", "alert_record", ["fingerprint"])
    op.create_index("ix_alert_record_alert_name", "alert_record", ["alert_name"])
    op.create_index("ix_alert_record_service", "alert_record", ["service"])
    op.create_index("ix_alert_record_environment", "alert_record", ["environment"])
    op.create_index("ix_alert_record_status", "alert_record", ["status"])

    # 4. rca_run
    op.create_table(
        "rca_run",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("alert_id", sa.String(length=64), sa.ForeignKey("alert_record.id"), nullable=False),
        sa.Column("analysis_version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("state", sa.String(length=32), nullable=False),
        sa.Column("provider", sa.String(length=64), nullable=True),
        sa.Column("model", sa.String(length=128), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.UniqueConstraint("alert_id", "analysis_version", name="uq_rca_run_alert_version"),
    )
    op.create_index("ix_rca_run_alert_id", "rca_run", ["alert_id"])
    op.create_index("ix_rca_run_state", "rca_run", ["state"])

    # 5. evidence_reference
    op.create_table(
        "evidence_reference",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("run_id", sa.String(length=64), sa.ForeignKey("rca_run.id"), nullable=False),
        sa.Column("type", sa.String(length=32), nullable=False),
        sa.Column("query_template_id", sa.String(length=128), nullable=False),
        sa.Column("parameters", sa.JSON(), nullable=False),
        sa.Column("time_range", sa.JSON(), nullable=False),
        sa.Column("checksum", sa.String(length=128), nullable=False),
        sa.Column("redacted_excerpt", sa.Text(), nullable=False),
        sa.Column("freshness", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_evidence_reference_run_id", "evidence_reference", ["run_id"])

    # 6. rca_report
    op.create_table(
        "rca_report",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("run_id", sa.String(length=64), sa.ForeignKey("rca_run.id"), unique=True, nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("root_causes", sa.JSON(), nullable=False),
        sa.Column("suggested_actions", sa.JSON(), nullable=False),
        sa.Column("missing_data", sa.JSON(), nullable=False),
        sa.Column("overall_confidence", sa.Float(), nullable=False),
        sa.Column("schema_version", sa.String(length=32), nullable=False, server_default="1.0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_rca_report_run_id", "rca_report", ["run_id"])

    # 7. notification_attempt
    op.create_table(
        "notification_attempt",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("channel", sa.String(length=32), nullable=False),
        sa.Column("alert_id", sa.String(length=64), nullable=False),
        sa.Column("run_id", sa.String(length=64), nullable=False),
        sa.Column("dedup_key", sa.String(length=256), unique=True, nullable=False),
        sa.Column("state", sa.String(length=32), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("provider_message_id", sa.String(length=128), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_notification_attempt_alert_id", "notification_attempt", ["alert_id"])
    op.create_index("ix_notification_attempt_run_id", "notification_attempt", ["run_id"])
    op.create_index("ix_notification_attempt_dedup_key", "notification_attempt", ["dedup_key"])
    op.create_index("ix_notification_attempt_state", "notification_attempt", ["state"])


def downgrade() -> None:
    op.drop_table("notification_attempt")
    op.drop_table("rca_report")
    op.drop_table("evidence_reference")
    op.drop_table("rca_run")
    op.drop_table("alert_record")
    op.drop_table("inbox_event")
    op.drop_table("outbox_event")

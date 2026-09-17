"""Add chat sessions, incident collaboration schema, and Telegram history backfill.

Revision ID: 014_chat_sessions
Revises: 013_telegram_target_selection
Create Date: 2026-09-15
"""

from __future__ import annotations

from typing import Sequence, Union
from uuid import uuid4

from alembic import op
import sqlalchemy as sa


revision: str = "014_chat_sessions"
down_revision: Union[str, None] = "013_telegram_target_selection"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # -------------------------------------------------------------------------
    # 1. Create incident_case table
    # -------------------------------------------------------------------------
    op.create_table(
        "incident_case",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("correlation_key", sa.String(length=256), nullable=False),
        sa.Column("title", sa.String(length=256), nullable=False),
        sa.Column("primary_target_id", sa.String(length=128), nullable=True),
        sa.Column("status", sa.String(length=32), server_default="OPEN", nullable=False),
        sa.Column("opened_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("recovery_started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("close_after", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("context_snapshot", sa.JSON(), nullable=True),
        sa.Column("version", sa.Integer(), server_default="1", nullable=False),
        sa.Column("claim_token", sa.String(length=64), nullable=True),
        sa.Column("claimed_by", sa.String(length=128), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(
            "status IN ('OPEN', 'RECOVERY_PENDING', 'CLOSED')",
            name="ck_incident_case_status",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_incident_case_correlation_status",
        "incident_case",
        ["correlation_key", "status"],
        unique=False,
    )
    op.create_index(
        "ix_incident_case_close_due",
        "incident_case",
        ["status", "close_after"],
        unique=False,
    )
    op.create_index(
        "uq_incident_case_active_correlation",
        "incident_case",
        ["correlation_key"],
        unique=True,
        postgresql_where=sa.text("status IN ('OPEN', 'RECOVERY_PENDING')"),
        sqlite_where=sa.text("status IN ('OPEN', 'RECOVERY_PENDING')"),
    )

    # -------------------------------------------------------------------------
    # 2. Create incident_alert table
    # -------------------------------------------------------------------------
    op.create_table(
        "incident_alert",
        sa.Column("incident_id", sa.String(length=36), nullable=False),
        sa.Column("alert_id", sa.String(length=64), nullable=False),
        sa.Column("fingerprint", sa.String(length=128), nullable=False),
        sa.Column("alert_version", sa.Integer(), server_default="1", nullable=False),
        sa.Column("correlation_rule", sa.String(length=64), server_default="fingerprint", nullable=False),
        sa.Column("attached_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["alert_id"], ["alert_record.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["incident_id"], ["incident_case.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("incident_id", "alert_id"),
    )
    op.create_index("ix_incident_alert_alert_id", "incident_alert", ["alert_id"], unique=False)
    op.create_index("ix_incident_alert_fingerprint", "incident_alert", ["fingerprint"], unique=False)

    # -------------------------------------------------------------------------
    # 3. Create chat_session table
    # -------------------------------------------------------------------------
    op.create_table(
        "chat_session",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("incident_id", sa.String(length=36), nullable=True),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("title", sa.String(length=256), nullable=False),
        sa.Column("title_state", sa.String(length=32), server_default="NOT_REQUIRED", nullable=False),
        sa.Column("title_source", sa.String(length=32), server_default="INCIDENT", nullable=False),
        sa.Column("title_attempt", sa.Integer(), server_default="0", nullable=False),
        sa.Column("title_available_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("scope_type", sa.String(length=32), server_default="SYSTEM", nullable=False),
        sa.Column("target_id", sa.String(length=128), nullable=True),
        sa.Column("suite_id", sa.String(length=128), nullable=True),
        sa.Column("scenario_id", sa.String(length=128), nullable=True),
        sa.Column("lab_run_id", sa.String(length=64), nullable=True),
        sa.Column("context_snapshot", sa.JSON(), nullable=True),
        sa.Column("created_by_source", sa.String(length=32), nullable=False),
        sa.Column("created_by_actor_id", sa.String(length=128), nullable=False),
        sa.Column("created_by_display_name", sa.String(length=128), nullable=True),
        sa.Column("has_operator_activity", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("next_event_sequence", sa.Integer(), server_default="1", nullable=False),
        sa.Column("last_activity_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("archive_after", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("claim_token", sa.String(length=64), nullable=True),
        sa.Column("claimed_by", sa.String(length=128), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("kind IN ('INCIDENT', 'ADHOC')", name="ck_chat_session_kind"),
        sa.CheckConstraint("status IN ('ACTIVE', 'ARCHIVED', 'CLOSED')", name="ck_chat_session_status"),
        sa.CheckConstraint(
            "title_state IN ('NOT_REQUIRED', 'PENDING', 'RETRYING', 'READY', 'FAILED')",
            name="ck_chat_session_title_state",
        ),
        sa.CheckConstraint(
            "title_source IN ('INCIDENT', 'LLM', 'FALLBACK')",
            name="ck_chat_session_title_source",
        ),
        sa.CheckConstraint(
            "scope_type IN ('SYSTEM', 'TARGET', 'LAB_SCENARIO')",
            name="ck_chat_session_scope_type",
        ),
        sa.CheckConstraint(
            "created_by_source IN ('WEB', 'TELEGRAM', 'AGENT', 'SYSTEM')",
            name="ck_chat_session_created_source",
        ),
        sa.CheckConstraint(
            "(kind != 'INCIDENT') OR (incident_id IS NOT NULL)",
            name="ck_chat_session_incident_req",
        ),
        sa.CheckConstraint(
            "(kind != 'ADHOC') OR (incident_id IS NULL)",
            name="ck_chat_session_adhoc_req",
        ),
        sa.ForeignKeyConstraint(["incident_id"], ["incident_case.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("incident_id", name="uq_chat_session_incident_id"),
    )
    op.create_index(
        "ix_chat_session_actor_status",
        "chat_session",
        ["created_by_actor_id", "status", "last_activity_at", "id"],
        unique=False,
    )
    op.create_index(
        "ix_chat_session_last_activity",
        "chat_session",
        ["last_activity_at", "id"],
        unique=False,
    )
    op.create_index(
        "ix_chat_session_archive_due",
        "chat_session",
        ["status", "archive_after"],
        unique=False,
    )
    op.create_index(
        "ix_chat_session_title_due",
        "chat_session",
        ["title_state", "title_available_at"],
        unique=False,
    )

    # -------------------------------------------------------------------------
    # 4. Create chat_run table
    # -------------------------------------------------------------------------
    op.create_table(
        "chat_run",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("session_id", sa.String(length=36), nullable=False),
        sa.Column("state", sa.String(length=32), server_default="RUNNING", nullable=False),
        sa.Column("claim_token", sa.String(length=64), nullable=False),
        sa.Column("claimed_by", sa.String(length=128), nullable=False),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(
            "state IN ('RUNNING', 'COMPLETED', 'FAILED', 'CANCELLED')",
            name="ck_chat_run_state",
        ),
        sa.ForeignKeyConstraint(["session_id"], ["chat_session.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_chat_run_session_state", "chat_run", ["session_id", "state"], unique=False)
    op.create_index(
        "uq_chat_run_session_running",
        "chat_run",
        ["session_id"],
        unique=True,
        postgresql_where=sa.text("state = 'RUNNING'"),
        sqlite_where=sa.text("state = 'RUNNING'"),
    )

    # -------------------------------------------------------------------------
    # 5. Create chat_message table
    # -------------------------------------------------------------------------
    op.create_table(
        "chat_message",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("session_id", sa.String(length=36), nullable=False),
        sa.Column("run_id", sa.String(length=36), nullable=True),
        sa.Column("role", sa.String(length=32), nullable=False),
        sa.Column("actor_source", sa.String(length=32), nullable=False),
        sa.Column("actor_id", sa.String(length=128), nullable=False),
        sa.Column("actor_display_name", sa.String(length=128), nullable=True),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["run_id"], ["chat_run.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["session_id"], ["chat_session.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_chat_message_session_created",
        "chat_message",
        ["session_id", "created_at", "id"],
        unique=False,
    )

    # -------------------------------------------------------------------------
    # 6. Create chat_session_event table
    # -------------------------------------------------------------------------
    op.create_table(
        "chat_session_event",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("session_id", sa.String(length=36), nullable=False),
        sa.Column("run_id", sa.String(length=36), nullable=True),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("actor_source", sa.String(length=32), nullable=False),
        sa.Column("actor_id", sa.String(length=128), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["session_id"], ["chat_session.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("session_id", "sequence", name="uq_chat_session_event_seq"),
    )
    op.create_index(
        "ix_chat_session_event_lookup",
        "chat_session_event",
        ["session_id", "sequence"],
        unique=False,
    )

    # -------------------------------------------------------------------------
    # 7. Create chat_channel_binding table
    # -------------------------------------------------------------------------
    op.create_table(
        "chat_channel_binding",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("session_id", sa.String(length=36), nullable=False),
        sa.Column("channel", sa.String(length=32), nullable=False),
        sa.Column("external_chat_id", sa.String(length=128), nullable=False),
        sa.Column("external_message_id", sa.String(length=128), nullable=False),
        sa.Column("binding_kind", sa.String(length=32), nullable=False),
        sa.Column("notification_thread_id", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(
            "binding_kind IN ('ALERT_NOTIFICATION', 'DISCUSSION_PROMPT', 'ASSISTANT_REPLY')",
            name="ck_chat_channel_binding_kind",
        ),
        sa.ForeignKeyConstraint(["session_id"], ["chat_session.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "channel", "external_chat_id", "external_message_id", name="uq_chat_channel_binding_target"
        ),
    )
    op.create_index("ix_chat_channel_binding_session_id", "chat_channel_binding", ["session_id"], unique=False)

    # -------------------------------------------------------------------------
    # 8. Extend existing Telegram tables using batch_alter_table
    # -------------------------------------------------------------------------
    with op.batch_alter_table("telegram_chat_update") as batch_op:
        batch_op.add_column(sa.Column("reply_to_message_id", sa.BigInteger(), nullable=True))
        batch_op.add_column(sa.Column("callback_query_id", sa.String(length=128), nullable=True))
        batch_op.add_column(sa.Column("callback_data", sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column("session_id", sa.String(length=36), nullable=True))

    with op.batch_alter_table("telegram_chat_target") as batch_op:
        batch_op.add_column(sa.Column("adhoc_session_id", sa.String(length=36), nullable=True))

    with op.batch_alter_table("telegram_chat_message") as batch_op:
        batch_op.add_column(sa.Column("session_id", sa.String(length=36), nullable=True))

    # -------------------------------------------------------------------------
    # 9. Backfill legacy Telegram messages into ARCHIVED ad-hoc sessions
    # -------------------------------------------------------------------------
    connection = op.get_bind()
    legacy_pairs = connection.execute(
        sa.text("SELECT DISTINCT chat_id, user_id FROM telegram_chat_message ORDER BY chat_id, user_id")
    ).mappings().all()

    for pair in legacy_pairs:
        chat_id = pair["chat_id"]
        user_id = pair["user_id"]
        session_id = str(uuid4())

        messages = connection.execute(
            sa.text("""
                SELECT id, role, content, source_update_id, run_id, created_at
                FROM telegram_chat_message
                WHERE chat_id = :chat_id AND user_id = :user_id
                ORDER BY created_at ASC, id ASC
            """),
            {"chat_id": chat_id, "user_id": user_id},
        ).mappings().all()

        if not messages:
            continue

        target_row = connection.execute(
            sa.text("""
                SELECT target_id FROM telegram_chat_target
                WHERE chat_id = :chat_id AND user_id = :user_id
            """),
            {"chat_id": chat_id, "user_id": user_id},
        ).mappings().first()

        scope_type = "TARGET" if (target_row and target_row["target_id"]) else "SYSTEM"
        target_id = target_row["target_id"] if target_row else None

        first_user_msg = next((m for m in messages if m["role"] == "user"), messages[0])
        title = (first_user_msg["content"] or "").strip()[:80] or "Lịch sử Telegram cũ"

        min_created_at = messages[0]["created_at"]
        max_created_at = messages[-1]["created_at"]

        has_operator_msg = any(m.get("role") == "user" for m in messages)

        connection.execute(
            sa.text("""
                INSERT INTO chat_session (
                    id, incident_id, kind, status, title, title_state, title_source,
                    title_attempt, scope_type, target_id, created_by_source,
                    created_by_actor_id, created_by_display_name, has_operator_activity,
                    next_event_sequence, last_activity_at, archive_after, closed_at,
                    created_at, updated_at
                ) VALUES (
                    :id, NULL, 'ADHOC', 'ARCHIVED', :title, 'READY', 'FALLBACK',
                    0, :scope_type, :target_id, 'TELEGRAM',
                    :actor_id, 'Telegram User', :has_operator_activity,
                    :next_seq, :last_activity_at, :archive_after, :closed_at,
                    :created_at, :updated_at
                )
            """),
            {
                "id": session_id,
                "title": title,
                "scope_type": scope_type,
                "target_id": target_id,
                "actor_id": f"telegram:{user_id}",
                "has_operator_activity": has_operator_msg,
                "next_seq": len(messages) + 1,
                "last_activity_at": max_created_at,
                "archive_after": max_created_at,
                "closed_at": None,
                "created_at": min_created_at,
                "updated_at": max_created_at,
            },
        )

        connection.execute(
            sa.text("""
                UPDATE telegram_chat_message
                SET session_id = :session_id
                WHERE chat_id = :chat_id AND user_id = :user_id
            """),
            {"session_id": session_id, "chat_id": chat_id, "user_id": user_id},
        )

        for msg in messages:
            is_assistant = (msg["role"] or "").lower() == "assistant"
            actor_source = "AGENT" if is_assistant else "TELEGRAM"
            actor_id = "agent:telegram" if is_assistant else f"telegram:{user_id}"
            actor_name = "AIOps Assistant" if is_assistant else "Telegram User"
            msg_role = "ASSISTANT" if is_assistant else "USER"
            connection.execute(
                sa.text("""
                    INSERT INTO chat_message (
                        id, session_id, run_id, role, actor_source, actor_id,
                        actor_display_name, content, created_at
                    ) VALUES (
                        :id, :session_id, NULL, :role, :actor_source, :actor_id,
                        :actor_display_name, :content, :created_at
                    )
                """),
                {
                    "id": msg["id"],
                    "session_id": session_id,
                    "role": msg_role,
                    "actor_source": actor_source,
                    "actor_id": actor_id,
                    "actor_display_name": actor_name,
                    "content": msg["content"],
                    "created_at": msg["created_at"],
                },
            )

        if target_row:
            connection.execute(
                sa.text("""
                    UPDATE telegram_chat_target
                    SET adhoc_session_id = :session_id
                    WHERE chat_id = :chat_id AND user_id = :user_id
                """),
                {"session_id": session_id, "chat_id": chat_id, "user_id": user_id},
            )


def downgrade() -> None:
    # -------------------------------------------------------------------------
    # 1. Revert Telegram table columns in safe order
    # -------------------------------------------------------------------------
    with op.batch_alter_table("telegram_chat_target") as batch_op:
        batch_op.drop_column("adhoc_session_id")

    with op.batch_alter_table("telegram_chat_update") as batch_op:
        batch_op.drop_column("session_id")
        batch_op.drop_column("callback_data")
        batch_op.drop_column("callback_query_id")
        batch_op.drop_column("reply_to_message_id")

    with op.batch_alter_table("telegram_chat_message") as batch_op:
        batch_op.drop_column("session_id")

    # -------------------------------------------------------------------------
    # 2. Drop new tables in reverse dependency order
    # -------------------------------------------------------------------------
    op.drop_index("ix_chat_channel_binding_session_id", table_name="chat_channel_binding")
    op.drop_table("chat_channel_binding")

    op.drop_index("ix_chat_session_event_lookup", table_name="chat_session_event")
    op.drop_table("chat_session_event")

    op.drop_index("ix_chat_message_session_created", table_name="chat_message")
    op.drop_table("chat_message")

    op.drop_index("uq_chat_run_session_running", table_name="chat_run")
    op.drop_index("ix_chat_run_session_state", table_name="chat_run")
    op.drop_table("chat_run")

    op.drop_index("ix_chat_session_title_due", table_name="chat_session")
    op.drop_index("ix_chat_session_archive_due", table_name="chat_session")
    op.drop_index("ix_chat_session_last_activity", table_name="chat_session")
    op.drop_index("ix_chat_session_actor_status", table_name="chat_session")
    op.drop_table("chat_session")

    op.drop_index("ix_incident_alert_fingerprint", table_name="incident_alert")
    op.drop_index("ix_incident_alert_alert_id", table_name="incident_alert")
    op.drop_table("incident_alert")

    op.drop_index("uq_incident_case_active_correlation", table_name="incident_case")
    op.drop_index("ix_incident_case_close_due", table_name="incident_case")
    op.drop_index("ix_incident_case_correlation_status", table_name="incident_case")
    op.drop_table("incident_case")

"""Integration tests for revision 014_chat_sessions migration, backfill, and downgrade."""

from __future__ import annotations

from importlib import import_module
from alembic.migration import MigrationContext
from alembic.operations import Operations
import pytest
import sqlalchemy as sa
from sqlalchemy import create_engine, inspect

from aiops_its.chat_sessions import persistence as chat_session_persistence


def test_chat_session_persistence_model_metadata():
    """Verify ChatSessionModel registers correctly on Base.metadata."""
    assert chat_session_persistence.ChatSessionModel.__tablename__ == "chat_session"
    assert chat_session_persistence.IncidentCaseModel.__tablename__ == "incident_case"
    assert chat_session_persistence.IncidentAlertModel.__tablename__ == "incident_alert"
    assert chat_session_persistence.ChatMessageModel.__tablename__ == "chat_message"
    assert chat_session_persistence.ChatRunModel.__tablename__ == "chat_run"
    assert chat_session_persistence.ChatSessionEventModel.__tablename__ == "chat_session_event"
    assert chat_session_persistence.ChatChannelBindingModel.__tablename__ == "chat_channel_binding"

    model_columns = set(chat_session_persistence.ChatSessionModel.__table__.columns.keys())
    assert "has_operator_activity" in model_columns
    assert "closed_at" in model_columns


def _setup_prerequisite_tables(connection: sa.Connection) -> None:
    """Create prerequisite tables mimicking state at revision 013."""
    connection.exec_driver_sql(
        """
        CREATE TABLE alert_record (
            id VARCHAR(64) PRIMARY KEY,
            fingerprint VARCHAR(128) NOT NULL,
            alert_name VARCHAR(128) NOT NULL,
            service VARCHAR(128) NOT NULL,
            environment VARCHAR(64) NOT NULL,
            severity VARCHAR(32) NOT NULL,
            status VARCHAR(32) NOT NULL,
            starts_at DATETIME NOT NULL,
            ends_at DATETIME,
            labels JSON NOT NULL,
            annotations JSON NOT NULL,
            received_at DATETIME NOT NULL,
            last_seen_at DATETIME NOT NULL,
            content_hash VARCHAR(64) NOT NULL,
            version INTEGER NOT NULL DEFAULT 1
        )
        """
    )
    connection.exec_driver_sql(
        """
        CREATE TABLE telegram_chat_update (
            update_id BIGINT PRIMARY KEY,
            message_id BIGINT NOT NULL,
            chat_id BIGINT NOT NULL,
            user_id BIGINT NOT NULL,
            username VARCHAR(128),
            text TEXT NOT NULL,
            state VARCHAR(24) NOT NULL,
            attempts INTEGER NOT NULL,
            available_at DATETIME NOT NULL,
            claimed_at DATETIME,
            completed_at DATETIME,
            run_id VARCHAR(64),
            last_error_code VARCHAR(64),
            created_at DATETIME NOT NULL
        )
        """
    )
    connection.exec_driver_sql(
        """
        CREATE TABLE telegram_chat_message (
            id VARCHAR(36) PRIMARY KEY,
            chat_id BIGINT NOT NULL,
            user_id BIGINT NOT NULL,
            role VARCHAR(16) NOT NULL,
            content TEXT NOT NULL,
            source_update_id BIGINT,
            run_id VARCHAR(64),
            created_at DATETIME NOT NULL
        )
        """
    )
    connection.exec_driver_sql(
        """
        CREATE TABLE telegram_chat_target (
            chat_id BIGINT NOT NULL,
            user_id BIGINT NOT NULL,
            target_id VARCHAR(128) NOT NULL,
            updated_at DATETIME NOT NULL,
            PRIMARY KEY (chat_id, user_id)
        )
        """
    )


def test_chat_session_migration_upgrade_backfill_and_downgrade(monkeypatch):
    migration = import_module("aiops_its.migrations.versions.014_chat_sessions")
    engine = create_engine("sqlite:///:memory:")

    try:
        with engine.begin() as connection:
            _setup_prerequisite_tables(connection)

            # Seed prerequisite alert
            connection.exec_driver_sql(
                """
                INSERT INTO alert_record (
                    id, fingerprint, alert_name, service, environment, severity,
                    status, starts_at, ends_at, labels, annotations, received_at,
                    last_seen_at, content_hash, version
                ) VALUES (
                    'alert-1', 'fp-1', 'LatencyHigh', 'hotel-reservation', 'development',
                    'critical', 'FIRING', '2026-09-14 10:00:00', NULL, '{}', '{}',
                    '2026-09-14 10:00:01', '2026-09-14 10:00:01', 'hash-1', 1
                )
                """
            )

            # Seed legacy telegram messages for one (chat_id=2001, user_id=3001)
            connection.exec_driver_sql(
                """
                INSERT INTO telegram_chat_message (
                    id, chat_id, user_id, role, content, source_update_id, run_id, created_at
                ) VALUES
                ('msg-1', 2001, 3001, 'user', 'Kiểm tra độ trễ hotel service', 101, NULL, '2026-09-14 10:05:00'),
                ('msg-2', 2001, 3001, 'assistant', 'Đang phân tích độ trễ hotel service...', 101, 'run-1', '2026-09-14 10:05:02')
                """
            )

            # Seed target configuration
            connection.exec_driver_sql(
                """
                INSERT INTO telegram_chat_target (chat_id, user_id, target_id, updated_at)
                VALUES (2001, 3001, 'hotel-reservation', '2026-09-14 10:00:00')
                """
            )

            operations = Operations(MigrationContext.configure(connection))
            monkeypatch.setattr(migration, "op", operations)

            # -----------------------------------------------------------------
            # 1. Execute Upgrade
            # -----------------------------------------------------------------
            migration.upgrade()

            inspector = inspect(connection)
            table_names = set(inspector.get_table_names())

            expected_tables = {
                "incident_case",
                "incident_alert",
                "chat_session",
                "chat_message",
                "chat_run",
                "chat_session_event",
                "chat_channel_binding",
            }
            assert expected_tables.issubset(table_names)

            session_cols = {col["name"] for col in inspector.get_columns("chat_session")}
            assert {
                "incident_id",
                "kind",
                "status",
                "scope_type",
                "archive_after",
                "has_operator_activity",
                "closed_at",
            }.issubset(session_cols)

            session_col_defs = {col["name"]: col for col in inspector.get_columns("chat_session")}
            assert session_col_defs["has_operator_activity"]["nullable"] is False
            assert session_col_defs["closed_at"]["nullable"] is True

            update_cols = {col["name"] for col in inspector.get_columns("telegram_chat_update")}
            assert {"reply_to_message_id", "callback_query_id", "callback_data", "session_id"}.issubset(update_cols)

            target_cols = {col["name"] for col in inspector.get_columns("telegram_chat_target")}
            assert "adhoc_session_id" in target_cols

            message_cols = {col["name"] for col in inspector.get_columns("telegram_chat_message")}
            assert "session_id" in message_cols

            # -----------------------------------------------------------------
            # 2. Assert Backfill Correctness
            # -----------------------------------------------------------------
            # Assert exactly one adhoc archived session was created
            sessions = connection.execute(
                sa.text(
                    "SELECT id, kind, status, scope_type, target_id, title, created_by_actor_id, "
                    "has_operator_activity, closed_at FROM chat_session"
                )
            ).mappings().all()
            assert len(sessions) == 1
            created_session = sessions[0]
            created_session_id = created_session["id"]
            assert created_session["kind"] == "ADHOC"
            assert created_session["status"] == "ARCHIVED"
            assert created_session["scope_type"] == "TARGET"
            assert created_session["target_id"] == "hotel-reservation"
            assert created_session["created_by_actor_id"] == "telegram:3001"
            assert created_session["title"] == "Kiểm tra độ trễ hotel service"
            assert bool(created_session["has_operator_activity"]) is True
            assert created_session["closed_at"] is None

            # Assert both legacy telegram_chat_message rows received that session_id
            legacy_msgs = connection.execute(
                sa.text("SELECT id, session_id FROM telegram_chat_message WHERE chat_id = 2001 AND user_id = 3001 ORDER BY id")
            ).mappings().all()
            assert len(legacy_msgs) == 2
            assert legacy_msgs[0]["session_id"] == created_session_id
            assert legacy_msgs[1]["session_id"] == created_session_id

            # Assert telegram_chat_target adhoc_session_id was updated
            target_entry = connection.execute(
                sa.text("SELECT adhoc_session_id FROM telegram_chat_target WHERE chat_id = 2001 AND user_id = 3001")
            ).scalar_one()
            assert target_entry == created_session_id

            # Assert messages were copied to chat_message
            copied_msgs = connection.execute(
                sa.text("SELECT id, session_id, role, content FROM chat_message WHERE session_id = :sid ORDER BY id"),
                {"sid": created_session_id},
            ).mappings().all()
            assert len(copied_msgs) == 2
            assert copied_msgs[0]["content"] == "Kiểm tra độ trễ hotel service"
            assert copied_msgs[1]["content"] == "Đang phân tích độ trễ hotel service..."

            # -----------------------------------------------------------------
            # 3. Assert Partial Unique Index on chat_run
            # -----------------------------------------------------------------
            connection.exec_driver_sql(
                f"""
                INSERT INTO chat_run (id, session_id, state, claim_token, claimed_by, lease_expires_at, started_at)
                VALUES ('run-active-1', '{created_session_id}', 'RUNNING', 'token-1', 'web-operator', '2026-09-14 11:00:00', '2026-09-14 10:00:00')
                """
            )
            with pytest.raises(Exception):
                # Inserting second RUNNING run on same session must violate partial unique index
                connection.exec_driver_sql(
                    f"""
                    INSERT INTO chat_run (id, session_id, state, claim_token, claimed_by, lease_expires_at, started_at)
                    VALUES ('run-active-2', '{created_session_id}', 'RUNNING', 'token-2', 'web-operator', '2026-09-14 11:00:00', '2026-09-14 10:00:00')
                    """
                )

            # -----------------------------------------------------------------
            # 4. Execute Downgrade and Assert Clean Rollback
            # -----------------------------------------------------------------
            migration.downgrade()

            inspector_after = inspect(connection)
            remaining_tables = set(inspector_after.get_table_names())

            assert not expected_tables.intersection(remaining_tables)

            update_cols_after = {col["name"] for col in inspector_after.get_columns("telegram_chat_update")}
            assert not {"reply_to_message_id", "callback_query_id", "callback_data", "session_id"}.intersection(update_cols_after)

            target_cols_after = {col["name"] for col in inspector_after.get_columns("telegram_chat_target")}
            assert "adhoc_session_id" not in target_cols_after

            message_cols_after = {col["name"] for col in inspector_after.get_columns("telegram_chat_message")}
            assert "session_id" not in message_cols_after

            # Assert legacy telegram messages and target config remained intact
            retained_msgs = connection.execute(
                sa.text("SELECT id, content FROM telegram_chat_message WHERE chat_id = 2001 AND user_id = 3001 ORDER BY id")
            ).mappings().all()
            assert len(retained_msgs) == 2
            assert retained_msgs[0]["content"] == "Kiểm tra độ trễ hotel service"
            assert retained_msgs[1]["content"] == "Đang phân tích độ trễ hotel service..."

    finally:
        engine.dispose()

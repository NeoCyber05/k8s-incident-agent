from importlib import import_module

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect


def test_015_migration_creates_card_and_callback_tables(monkeypatch):
    migration = import_module("aiops_its.migrations.versions.015_telegram_action_cards")
    engine = create_engine("sqlite:///:memory:")
    try:
        with engine.begin() as connection:
            # Create prerequisite tables for foreign keys
            connection.exec_driver_sql(
                """
                CREATE TABLE action_request (
                    id VARCHAR(64) PRIMARY KEY
                )
                """
            )
            connection.exec_driver_sql(
                """
                CREATE TABLE chat_session (
                    id VARCHAR(36) PRIMARY KEY
                )
                """
            )

            operations = Operations(MigrationContext.configure(connection))
            monkeypatch.setattr(migration, "op", operations)

            migration.upgrade()

            inspector = inspect(connection)
            tables = set(inspector.get_table_names())
            assert {"telegram_action_card", "telegram_action_callback"}.issubset(tables)

            card_columns = {col["name"]: col for col in inspector.get_columns("telegram_action_card")}
            assert {
                "id",
                "action_request_id",
                "session_id",
                "chat_id",
                "message_id",
                "reply_to_message_id",
                "desired_action_lock_version",
                "rendered_action_lock_version",
                "rendered_state",
                "delivery_state",
                "available_at",
                "claimed_at",
                "lease_expires_at",
                "claim_token",
                "claimed_by",
                "attempt_count",
                "last_error_code",
                "last_error_message",
                "created_at",
                "updated_at",
            }.issubset(set(card_columns.keys()))

            # Check unique constraints or unique indexes on telegram_action_card
            unique_constraints = inspector.get_unique_constraints("telegram_action_card")
            unique_col_sets = [set(uc["column_names"]) for uc in unique_constraints]
            for idx in inspector.get_indexes("telegram_action_card"):
                if idx.get("unique"):
                    unique_col_sets.append(set(idx["column_names"]))
            assert {"action_request_id", "chat_id"} in unique_col_sets

            callback_columns = {col["name"]: col for col in inspector.get_columns("telegram_action_callback")}
            assert {
                "id",
                "card_id",
                "intent",
                "bound_user_id",
                "reason_code",
                "prompt_message_id",
                "expires_at",
                "consumed_at",
                "action_fingerprint_snapshot",
                "card_message_id_snapshot",
                "created_at",
            }.issubset(set(callback_columns.keys()))

            # Downgrade
            migration.downgrade()
            downgraded_tables = set(inspect(connection).get_table_names())
            assert "telegram_action_callback" not in downgraded_tables
            assert "telegram_action_card" not in downgraded_tables
    finally:
        engine.dispose()

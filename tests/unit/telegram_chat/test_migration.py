from importlib import import_module

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect


def test_telegram_chat_migration_upgrade_and_downgrade(monkeypatch):
    migration = import_module("aiops_its.migrations.versions.009_telegram_two_way_chat")
    engine = create_engine("sqlite:///:memory:")
    try:
        with engine.begin() as connection:
            operations = Operations(MigrationContext.configure(connection))
            monkeypatch.setattr(migration, "op", operations)

            migration.upgrade()

            tables = set(inspect(connection).get_table_names())
            assert {
                "telegram_chat_update",
                "telegram_chat_message",
                "telegram_tool_message",
            }.issubset(tables)
            assert {"update_id", "chat_id", "user_id", "state", "attempts"}.issubset(
                {column["name"] for column in inspect(connection).get_columns("telegram_chat_update")}
            )

            migration.downgrade()
            assert not {
                "telegram_chat_update",
                "telegram_chat_message",
                "telegram_tool_message",
            }.intersection(inspect(connection).get_table_names())
    finally:
        engine.dispose()

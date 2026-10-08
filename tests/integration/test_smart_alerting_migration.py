"""Migration tests for 022_smart_alerting (Task 7).

The upgrade/downgrade shape test runs against in-memory SQLite (no external
dependency) using the same "apply the raw migration module's upgrade()/
downgrade() against a bare connection" pattern already used elsewhere in this
file's siblings (see test_database_migrations.py).

The isolated-schema PostgreSQL run is opt-in via AIOPS_TEST_POSTGRES_URL; if
unset, it is skipped with an explicit reason, never silently treated as a
pass.
"""

from __future__ import annotations

import os
from importlib import import_module

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine, AsyncSession


def _require_postgres_url() -> str:
    url = os.environ.get("AIOPS_TEST_POSTGRES_URL")
    if not url:
        pytest.skip("AIOPS_TEST_POSTGRES_URL not set; skipping PostgreSQL-only migration test")
    return url


def _to_sqlalchemy_async_url(url: str) -> str:
    if url.startswith("postgresql+asyncpg://"):
        return url
    if url.startswith("postgresql://"):
        return url.replace("postgresql://", "postgresql+asyncpg://", 1)
    if url.startswith("postgres://"):
        return url.replace("postgres://", "postgresql+asyncpg://", 1)
    return url


def test_022_smart_alerting_migration_upgrade_and_downgrade_sqlite():
    migration = import_module("aiops_its.migrations.versions.022_smart_alerting")
    engine = create_engine("sqlite:///:memory:")
    try:
        with engine.begin() as connection:
            operations = Operations(MigrationContext.configure(connection))
            monkeypatch_op = migration.op
            migration.op = operations
            try:
                migration.upgrade()

                inspector = inspect(connection)
                tables = set(inspector.get_table_names())
                assert "smart_monitor_state" in tables
                assert "smart_monitor_snapshot" in tables

                state_cols = {c["name"] for c in inspector.get_columns("smart_monitor_state")}
                for expected in (
                    "source_id",
                    "segment",
                    "environment",
                    "application_id",
                    "monitor_id",
                    "entity_id",
                    "phase",
                    "revision",
                    "last_observation_id",
                    "disposed",
                    "claim_token",
                    "claimed_by",
                    "lease_expires_at",
                    "latest_evidence_snapshot_id",
                    "latest_evidence_evaluated_at",
                ):
                    assert expected in state_cols, expected

                snapshot_cols = {c["name"] for c in inspector.get_columns("smart_monitor_snapshot")}
                for expected in ("state_id", "sequence", "kind", "evaluated_at", "result"):
                    assert expected in snapshot_cols, expected

                # Exercise the uniqueness + identity constraints end to end.
                connection.exec_driver_sql(
                    """
                    INSERT INTO smart_monitor_state (
                        id, source_id, segment, environment, application_id,
                        monitor_id, entity_id, labels, anomalous_streak,
                        normal_streak, revision, disposed, next_snapshot_sequence,
                        created_at, updated_at
                    ) VALUES (
                        'state-1', 'vietops-local', 'simulator', 'test', 'its-traffic-network',
                        'camera-bitrate', 'CAM-01', '[]', 0, 0, 0, 0, 1,
                        '2026-10-07 00:00:00', '2026-10-07 00:00:00'
                    )
                    """
                )
                connection.exec_driver_sql(
                    """
                    INSERT INTO smart_monitor_snapshot (
                        id, state_id, sequence, kind, phase, evaluated_at, result, created_at
                    ) VALUES (
                        'snap-1', 'state-1', 1, 'transition', 'pending', 60.0, '{}', '2026-10-07 00:00:00'
                    )
                    """
                )
                row = connection.exec_driver_sql(
                    "SELECT phase FROM smart_monitor_snapshot WHERE id = 'snap-1'"
                ).one()
                assert row[0] == "pending"

                migration.downgrade()
                downgraded_tables = set(inspect(connection).get_table_names())
                assert "smart_monitor_state" not in downgraded_tables
                assert "smart_monitor_snapshot" not in downgraded_tables
            finally:
                migration.op = monkeypatch_op
    finally:
        engine.dispose()


@pytest.mark.asyncio
async def test_022_smart_alerting_migration_upgrade_and_downgrade_postgres_isolated_schema():
    """Run the actual 022_smart_alerting upgrade()/downgrade() (not hand-SQL,
    not Base.metadata.create_all) against an isolated schema on a real
    PostgreSQL instance.

    Skipped (not "passed") unless AIOPS_TEST_POSTGRES_URL is set.
    """

    raw_url = _require_postgres_url()
    sqlalchemy_url = _to_sqlalchemy_async_url(raw_url)

    import re
    import uuid

    token = uuid.uuid4().hex
    schema = f"test_smart_{token}"
    if not re.fullmatch(r"test_smart_[0-9a-f]{32}", schema):
        pytest.fail("unexpected schema token shape")

    migration = import_module("aiops_its.migrations.versions.022_smart_alerting")

    admin_engine = create_async_engine(sqlalchemy_url, echo=False)
    async with admin_engine.begin() as conn:
        await conn.execute(text(f'CREATE SCHEMA "{schema}"'))

    engine = create_async_engine(
        sqlalchemy_url,
        echo=False,
        connect_args={"server_settings": {"search_path": schema}},
    )

    def _run_upgrade(sync_conn):
        operations = Operations(MigrationContext.configure(sync_conn))
        original_op = migration.op
        migration.op = operations
        try:
            migration.upgrade()
        finally:
            migration.op = original_op

    def _run_downgrade(sync_conn):
        operations = Operations(MigrationContext.configure(sync_conn))
        original_op = migration.op
        migration.op = operations
        try:
            migration.downgrade()
        finally:
            migration.op = original_op

    try:
        async with engine.begin() as conn:
            await conn.run_sync(_run_upgrade)

        session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
        async with session_factory() as session:
            tables = (
                await session.execute(
                    text("SELECT table_name FROM information_schema.tables WHERE table_schema = :schema"),
                    {"schema": schema},
                )
            ).scalars().all()
            assert "smart_monitor_state" in tables
            assert "smart_monitor_snapshot" in tables

        async with engine.begin() as conn:
            await conn.run_sync(_run_downgrade)

        async with session_factory() as session:
            tables_after = (
                await session.execute(
                    text("SELECT table_name FROM information_schema.tables WHERE table_schema = :schema"),
                    {"schema": schema},
                )
            ).scalars().all()
            assert "smart_monitor_state" not in tables_after
            assert "smart_monitor_snapshot" not in tables_after
    finally:
        await engine.dispose()
        async with admin_engine.begin() as conn:
            await conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        await admin_engine.dispose()

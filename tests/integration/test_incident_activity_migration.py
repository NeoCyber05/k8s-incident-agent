"""Integration tests for revision 016_incident_operational_activity migration and backfill."""

from __future__ import annotations

from datetime import datetime, timezone
from importlib import import_module
import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
import sqlalchemy as sa
from sqlalchemy import create_engine, inspect

from aiops_its.chat_sessions import persistence as chat_session_persistence


def test_incident_activity_persistence_model_metadata():
    """Verify IncidentCaseModel has last_operational_activity_at and activity_time_estimated."""
    assert chat_session_persistence.IncidentCaseModel.__tablename__ == "incident_case"

    model_columns = {col.name: col for col in chat_session_persistence.IncidentCaseModel.__table__.columns}
    assert "last_operational_activity_at" in model_columns
    assert "activity_time_estimated" in model_columns

    assert model_columns["last_operational_activity_at"].nullable is False
    assert model_columns["activity_time_estimated"].nullable is False


def _setup_prerequisite_tables(connection: sa.Connection) -> None:
    """Create prerequisite tables mimicking state at revision 015."""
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
        CREATE TABLE incident_case (
            id VARCHAR(36) PRIMARY KEY,
            correlation_key VARCHAR(256) NOT NULL,
            title VARCHAR(256) NOT NULL,
            primary_target_id VARCHAR(128),
            status VARCHAR(32) NOT NULL DEFAULT 'OPEN',
            opened_at DATETIME NOT NULL,
            recovery_started_at DATETIME,
            close_after DATETIME,
            closed_at DATETIME,
            context_snapshot JSON,
            version INTEGER NOT NULL DEFAULT 1,
            claim_token VARCHAR(64),
            claimed_by VARCHAR(128),
            lease_expires_at DATETIME,
            created_at DATETIME NOT NULL,
            updated_at DATETIME NOT NULL
        )
        """
    )
    connection.exec_driver_sql(
        """
        CREATE TABLE incident_alert (
            incident_id VARCHAR(36) NOT NULL,
            alert_id VARCHAR(64) NOT NULL,
            fingerprint VARCHAR(128) NOT NULL,
            alert_version INTEGER NOT NULL DEFAULT 1,
            correlation_rule VARCHAR(64) NOT NULL DEFAULT 'fingerprint',
            attached_at DATETIME NOT NULL,
            resolved_at DATETIME,
            last_seen_at DATETIME NOT NULL,
            PRIMARY KEY (incident_id, alert_id),
            FOREIGN KEY (incident_id) REFERENCES incident_case(id),
            FOREIGN KEY (alert_id) REFERENCES alert_record(id)
        )
        """
    )


def test_incident_activity_migration_upgrade_backfill_and_downgrade(monkeypatch):
    migration = import_module("aiops_its.migrations.versions.016_incident_operational_activity")
    engine = create_engine("sqlite:///:memory:")

    try:
        with engine.begin() as connection:
            _setup_prerequisite_tables(connection)

            # Seed alert records
            connection.exec_driver_sql(
                """
                INSERT INTO alert_record (
                    id, fingerprint, alert_name, service, environment, severity,
                    status, starts_at, ends_at, labels, annotations, received_at,
                    last_seen_at, content_hash, version
                ) VALUES
                ('alert-1', 'fp-1', 'HighLatency', 'hotel', 'prod', 'critical',
                 'RESOLVED', '2026-09-14 10:00:00', '2026-09-14 10:20:00', '{}', '{}',
                 '2026-09-14 10:00:01', '2026-09-14 10:20:00', 'h1', 1),
                ('alert-2', 'fp-2', 'HighErrors', 'hotel', 'prod', 'warning',
                 'RESOLVED', '2026-09-14 10:05:00', '2026-09-14 10:25:00', '{}', '{}',
                 '2026-09-14 10:05:01', '2026-09-14 10:25:00', 'h2', 1)
                """
            )

            # Seed legacy incident case with lease-driven updated_at much later (11:30:00)
            connection.exec_driver_sql(
                """
                INSERT INTO incident_case (
                    id, correlation_key, title, primary_target_id, status,
                    opened_at, recovery_started_at, close_after, closed_at,
                    version, created_at, updated_at
                ) VALUES (
                    'inc-legacy-1', 'hotel-corr', 'Legacy Case', 'hotel', 'RECOVERY_PENDING',
                    '2026-09-14 10:00:00', '2026-09-14 10:10:00', '2026-09-14 10:20:00', NULL,
                    1, '2026-09-14 10:00:00', '2026-09-14 11:30:00'
                )
                """
            )

            # Seed incident alerts
            connection.exec_driver_sql(
                """
                INSERT INTO incident_alert (
                    incident_id, alert_id, fingerprint, alert_version, correlation_rule,
                    attached_at, resolved_at, last_seen_at
                ) VALUES
                ('inc-legacy-1', 'alert-1', 'fp-1', 1, 'fingerprint',
                 '2026-09-14 10:00:00', '2026-09-14 10:20:00', '2026-09-14 10:20:00'),
                ('inc-legacy-1', 'alert-2', 'fp-2', 1, 'fingerprint',
                 '2026-09-14 10:05:00', '2026-09-14 10:25:00', '2026-09-14 10:25:00')
                """
            )

            operations = Operations(MigrationContext.configure(connection))
            monkeypatch.setattr(migration, "op", operations)

            # -----------------------------------------------------------------
            # 1. Execute Upgrade
            # -----------------------------------------------------------------
            migration.upgrade()

            inspector = inspect(connection)
            cols = {col["name"]: col for col in inspector.get_columns("incident_case")}
            assert "last_operational_activity_at" in cols
            assert "activity_time_estimated" in cols
            assert cols["last_operational_activity_at"]["nullable"] is False
            assert cols["activity_time_estimated"]["nullable"] is False

            indexes = {idx["name"]: idx for idx in inspector.get_indexes("incident_case")}
            assert "ix_incident_case_activity" in indexes

            # -----------------------------------------------------------------
            # 2. Assert Backfill Correctness
            # -----------------------------------------------------------------
            migrated = connection.execute(
                sa.text("""
                    SELECT last_operational_activity_at, activity_time_estimated, updated_at
                    FROM incident_case WHERE id = 'inc-legacy-1'
                """)
            ).mappings().one()

            assert migrated["activity_time_estimated"] in (True, 1)
            # Max operational timestamp is 10:25:00 (alert-2 resolved_at), not updated_at (11:30:00)
            assert "10:25:00" in str(migrated["last_operational_activity_at"])
            assert str(migrated["last_operational_activity_at"]) != str(migrated["updated_at"])

            # -----------------------------------------------------------------
            # 3. Execute Downgrade
            # -----------------------------------------------------------------
            migration.downgrade()

            inspector_after = inspect(connection)
            cols_after = {col["name"] for col in inspector_after.get_columns("incident_case")}
            assert "last_operational_activity_at" not in cols_after
            assert "activity_time_estimated" not in cols_after
    finally:
        engine.dispose()

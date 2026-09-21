import json
from importlib import import_module

import pytest
from datetime import datetime, timezone
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from aiops_its.platform_kernel.database import Base, UnitOfWork
from aiops_its.platform_kernel.events import EventEnvelope
from aiops_its.platform_kernel.messaging import InboxRepository, OutboxRepository
from aiops_its.alerts.domain import AlertRecord, AlertStatus, compute_alert_content_hash
from aiops_its.alerts.events import AlertRaisedV1
from aiops_its.alerts.repository import AlertRepository
from aiops_its.rca.domain import EvidenceReference, RcaReport, RcaRun, RcaState
from aiops_its.rca.persistence import RcaReportModel
from aiops_its.rca.repository import RcaRepository
from aiops_its.rca.trace import (
    TraceEventDraft,
    TraceEventKind,
    TraceEventStatus,
    TraceRecorder,
)
from aiops_its.notifications.domain import NotificationAttempt, NotificationChannel
from aiops_its.notifications.repository import NotificationRepository


def test_rca_trace_events_migration_upgrade_default_and_downgrade(monkeypatch):
    migration = import_module(
        "aiops_its.migrations.versions.008_rca_trace_events"
    )
    engine = create_engine("sqlite:///:memory:")
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "CREATE TABLE rca_report (id VARCHAR(64) PRIMARY KEY)"
            )
            operations = Operations(MigrationContext.configure(connection))
            monkeypatch.setattr(migration, "op", operations)

            migration.upgrade()
            columns_after_upgrade = {
                column["name"]: column
                for column in inspect(connection).get_columns("rca_report")
            }
            assert columns_after_upgrade["trace_events"]["nullable"] is True
            connection.exec_driver_sql(
                "INSERT INTO rca_report (id) VALUES ('legacy-report')"
            )
            stored_default = connection.exec_driver_sql(
                "SELECT trace_events FROM rca_report WHERE id = 'legacy-report'"
            ).scalar_one()
            assert json.loads(stored_default) == []

            migration.downgrade()
            assert "trace_events" not in {
                column["name"]
                for column in inspect(connection).get_columns("rca_report")
            }
    finally:
        engine.dispose()


@pytest.fixture
async def test_session():
    # Use SQLite in-memory async engine for fast unit/integration testing
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with session_factory() as session:
        yield session

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await engine.dispose()


@pytest.mark.asyncio
async def test_unit_of_work_and_outbox_transaction(test_session):
    uow = UnitOfWork(test_session)
    alert_repo = AlertRepository(test_session)

    starts_at = datetime(2026, 8, 26, 10, 0, 0, tzinfo=timezone.utc)
    alert = AlertRecord.raise_alert(
        fingerprint="fp-100",
        alert_name="HighErrorRate",
        service="sample-service",
        environment="development",
        severity="critical",
        starts_at=starts_at,
    )
    await alert_repo.save(alert)

    event_payload = AlertRaisedV1(
        alert_id=alert.id,
        fingerprint=alert.fingerprint,
        alert_name=alert.alert_name,
        service=alert.service,
        environment=alert.environment,
        severity=alert.severity,
        starts_at=alert.starts_at,
    )
    envelope = EventEnvelope[AlertRaisedV1](
        event_type="alerts.normalized.v1",
        partition_key=alert.fingerprint,
        data=event_payload,
    )

    await uow.commit_with_events([envelope])

    # Verify alert was saved
    fetched_alert = await alert_repo.get_by_id(alert.id)
    assert fetched_alert is not None
    assert fetched_alert.fingerprint == "fp-100"

    # Verify outbox event was saved
    unpublished = await OutboxRepository.fetch_unpublished(test_session)
    assert len(unpublished) == 1
    assert unpublished[0].event_id == envelope.event_id
    assert unpublished[0].topic == "alerts.normalized.v1"


@pytest.mark.asyncio
async def test_inbox_claim_deduplication(test_session):
    claimed_first = await InboxRepository.claim(test_session, "rca-worker", "evt-123")
    assert claimed_first is True
    await test_session.commit()

    claimed_second = await InboxRepository.claim(test_session, "rca-worker", "evt-123")
    assert claimed_second is False

    # Different consumer can claim same event
    claimed_other = await InboxRepository.claim(test_session, "notification-worker", "evt-123")
    assert claimed_other is True
    await test_session.commit()


@pytest.mark.asyncio
async def test_rca_and_notification_persistence(test_session):
    alert_repo = AlertRepository(test_session)
    rca_repo = RcaRepository(test_session)
    notif_repo = NotificationRepository(test_session)

    # 1. Create alert
    alert = AlertRecord.raise_alert(
        fingerprint="fp-200",
        alert_name="HighErrorRate",
        service="sample-service",
        environment="development",
        severity="critical",
        starts_at=datetime.now(timezone.utc),
    )
    await alert_repo.save(alert)
    await test_session.commit()

    # 2. Create RCA run
    run = RcaRun.create(alert_id=alert.id, analysis_version=1)
    run.transition_to(RcaState.COLLECTING_CONTEXT)
    await rca_repo.save_run(run)
    await test_session.commit()

    # 3. Add evidence
    evidence = EvidenceReference(
        id="ev-1",
        run_id=run.id,
        type="METRIC",
        query_template_id="http_requests_5xx_rate",
        parameters={"service": "sample-service"},
        time_range={"start": "2026-08-26T10:00:00Z", "end": "2026-08-26T10:10:00Z"},
        checksum="sha256:abc123",
        redacted_excerpt="rate(5xx) = 15.2 req/s",
    )
    await rca_repo.save_evidences([evidence])

    # 4. Save report
    trace_recorder = TraceRecorder()
    first_trace = trace_recorder.record(TraceEventDraft(
        phase="collect",
        kind=TraceEventKind.TOOL_ACTION,
        status=TraceEventStatus.COMPLETED,
        tool="query_prometheus",
        args={"service": "sample-service", "token": "secret-token"},
    ))
    first_trace.started_at = datetime(2026, 9, 6, 10, 1, tzinfo=timezone.utc)
    first_trace.completed_at = datetime(2026, 9, 6, 10, 2, tzinfo=timezone.utc)
    trace_recorder.record(TraceEventDraft(
        phase="collect",
        kind=TraceEventKind.EVIDENCE,
        status=TraceEventStatus.COMPLETED,
        observation_summary="5xx rate is elevated",
        evidence_ids=["ev-1"],
    ))
    report = RcaReport(
        id="rep-1",
        run_id=run.id,
        summary="Service sample-service is failing with database connection timeouts",
        root_causes=[{
            "rank": 1,
            "title": "Database connection pool timeout",
            "explanation": "High error rate correlated with connection pool exhaustion",
            "confidence": 0.9,
            "evidence_ids": ["ev-1"],
        }],
        suggested_actions=[{
            "priority": 1,
            "action": "Check active database connections",
            "reason": "Verify pool exhaustion",
            "risk": "LOW",
        }],
        missing_data=[],
        overall_confidence=0.9,
        trace_events=trace_recorder.events,
    )
    await rca_repo.save_report(report)

    run.transition_to(RcaState.COMPLETED)
    await rca_repo.save_run(run)
    await test_session.commit()

    # Verify RCA fetched with relations
    fetched_run = await rca_repo.get_run_by_id(run.id)
    assert fetched_run is not None
    assert fetched_run.state == RcaState.COMPLETED
    assert len(fetched_run.evidences) == 1
    assert fetched_run.report is not None
    assert fetched_run.report.overall_confidence == 0.9
    assert [event.sequence for event in fetched_run.report.trace_events] == [1, 2]
    assert fetched_run.report.trace_events[0].redacted_args["token"] == "[REDACTED]"
    assert fetched_run.report.trace_events[0].started_at == first_trace.started_at
    assert fetched_run.report.trace_events[0].completed_at == first_trace.completed_at
    assert fetched_run.report.trace_events[1].evidence_ids == ["ev-1"]

    # 5. Create notification attempt
    notif = NotificationAttempt.create(
        channel=NotificationChannel.TELEGRAM,
        alert_id=alert.id,
        run_id=run.id,
    )
    await notif_repo.save(notif)
    await test_session.commit()

    fetched_notif = await notif_repo.get_by_dedup_key(notif.dedup_key)
    assert fetched_notif is not None
    assert fetched_notif.state.value == "PENDING"


@pytest.mark.asyncio
async def test_legacy_rca_report_round_trip_defaults_missing_trace_to_empty(test_session):
    alert_repo = AlertRepository(test_session)
    rca_repo = RcaRepository(test_session)
    alert = AlertRecord.raise_alert(
        fingerprint="fp-legacy-report",
        alert_name="LegacyReport",
        service="legacy-service",
        environment="development",
        severity="warning",
        starts_at=datetime.now(timezone.utc),
    )
    await alert_repo.save(alert)
    run = RcaRun.create(alert_id=alert.id)
    await rca_repo.save_run(run)
    await test_session.commit()

    report = RcaReport(
        id="rep-legacy",
        run_id=run.id,
        summary="Legacy report",
        root_causes=[],
        suggested_actions=[],
        missing_data=[],
        overall_confidence=0.5,
        agent_thoughts=["Checked historical context"],
        tool_calls=[{"tool": "query_metrics", "status": "completed"}],
    )
    await rca_repo.save_report(report)
    await test_session.commit()

    await test_session.execute(
        update(RcaReportModel)
        .where(RcaReportModel.id == report.id)
        .values(trace_events=None)
    )
    await test_session.commit()

    fetched_run = await rca_repo.get_run_by_id(run.id)

    assert fetched_run is not None
    assert fetched_run.report is not None
    assert fetched_run.report.trace_events == []
    assert fetched_run.report.agent_thoughts == ["Checked historical context"]
    assert fetched_run.report.tool_calls == [{"tool": "query_metrics", "status": "completed"}]


def test_action_control_plane_migration_upgrade_and_downgrade(monkeypatch):
    migration = import_module("aiops_its.migrations.versions.010_action_control_plane")
    engine = create_engine("sqlite:///:memory:")
    try:
        with engine.begin() as connection:
            operations = Operations(MigrationContext.configure(connection))
            monkeypatch.setattr(migration, "op", operations)

            migration.upgrade()

            tables = set(inspect(connection).get_table_names())
            assert {
                "action_request",
                "action_approval",
                "action_execution",
                "action_audit_event",
            }.issubset(tables)
            request_columns = {
                column["name"]
                for column in inspect(connection).get_columns("action_request")
            }
            assert {
                "id",
                "idempotency_key",
                "fingerprint",
                "state",
                "lock_version",
                "claimed_at",
            }.issubset(request_columns)

            migration.downgrade()
            assert not {
                "action_request",
                "action_approval",
                "action_execution",
                "action_audit_event",
            }.intersection(inspect(connection).get_table_names())
    finally:
        engine.dispose()


def _table_columns(connection, table_name: str) -> dict:
    return {
        column["name"]: column
        for column in inspect(connection).get_columns(table_name)
    }


def unique_column_sets(inspector, table_name: str) -> list[set[str]]:
    sets: list[set[str]] = [
        set(constraint["column_names"])
        for constraint in inspector.get_unique_constraints(table_name)
    ]
    for index in inspector.get_indexes(table_name):
        if index.get("unique"):
            sets.append(set(index["column_names"]))
    return sets


def _index_by_name(inspector, table_name: str) -> dict:
    return {index["name"]: index for index in inspector.get_indexes(table_name)}


def _index_where_text(index: dict) -> str:
    dialect_options = index.get("dialect_options") or {}
    for key in ("postgresql_where", "sqlite_where"):
        clause = dialect_options.get(key)
        if clause is not None:
            return str(clause)
    return ""


def test_durable_alert_work_queue_migration_upgrade_and_downgrade(monkeypatch):
    migration = import_module(
        "aiops_its.migrations.versions.011_durable_alert_work_queue"
    )
    engine = create_engine("sqlite:///:memory:")
    try:
        with engine.begin() as connection:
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
                    version INTEGER NOT NULL DEFAULT 1
                )
                """
            )
            connection.exec_driver_sql(
                """
                CREATE TABLE rca_run (
                    id VARCHAR(64) PRIMARY KEY,
                    alert_id VARCHAR(64) NOT NULL,
                    analysis_version INTEGER NOT NULL DEFAULT 1,
                    state VARCHAR(32) NOT NULL,
                    provider VARCHAR(64),
                    model VARCHAR(128),
                    started_at DATETIME NOT NULL,
                    claimed_at DATETIME,
                    completed_at DATETIME,
                    error_code VARCHAR(64)
                )
                """
            )
            connection.exec_driver_sql(
                """
                CREATE TABLE notification_attempt (
                    id VARCHAR(64) PRIMARY KEY,
                    channel VARCHAR(32) NOT NULL,
                    alert_id VARCHAR(64) NOT NULL,
                    run_id VARCHAR(64) NOT NULL,
                    dedup_key VARCHAR(256) NOT NULL,
                    state VARCHAR(32) NOT NULL,
                    attempt INTEGER NOT NULL DEFAULT 0,
                    provider_message_id VARCHAR(128),
                    last_error TEXT,
                    created_at DATETIME NOT NULL,
                    updated_at DATETIME NOT NULL,
                    claimed_at DATETIME
                )
                """
            )
            connection.exec_driver_sql(
                """
                INSERT INTO alert_record (
                    id, fingerprint, alert_name, service, environment, severity,
                    status, starts_at, ends_at, labels, annotations, received_at, version
                ) VALUES (
                    'alert-1', 'fp-1', 'HighErrorRate', 'sample-service', 'development',
                    'critical', 'FIRING', '2026-09-12T10:00:00Z', NULL,
                    '{"service":"sample-service"}', '{"summary":"errors"}',
                    '2026-09-12T10:00:05Z', 1
                )
                """
            )
            connection.exec_driver_sql(
                """
                INSERT INTO rca_run (
                    id, alert_id, analysis_version, state, started_at, claimed_at
                ) VALUES (
                    'run-1', 'alert-1', 1, 'QUEUED', '2026-09-12T10:01:00Z', NULL
                )
                """
            )
            connection.exec_driver_sql(
                """
                INSERT INTO notification_attempt (
                    id, channel, alert_id, run_id, dedup_key, state, attempt,
                    created_at, updated_at
                ) VALUES (
                    'notif-1', 'TELEGRAM', 'alert-1', 'run-1',
                    'TELEGRAM:alert-1:run-1:v1', 'PENDING', 0,
                    '2026-09-12T10:02:00Z', '2026-09-12T10:02:00Z'
                )
                """
            )

            operations = Operations(MigrationContext.configure(connection))
            monkeypatch.setattr(migration, "op", operations)

            migration.upgrade()

            inspector = inspect(connection)
            columns = {
                "alert_record": _table_columns(connection, "alert_record"),
                "rca_run": _table_columns(connection, "rca_run"),
                "notification_attempt": _table_columns(connection, "notification_attempt"),
                "notification_thread": _table_columns(connection, "notification_thread"),
            }

            assert columns["alert_record"]["last_seen_at"]["nullable"] is False
            assert columns["alert_record"]["content_hash"]["nullable"] is False
            assert columns["rca_run"]["available_at"]["nullable"] is False
            assert columns["rca_run"]["lease_expires_at"]["nullable"] is True
            assert columns["rca_run"]["claim_token"]["nullable"] is True
            assert columns["rca_run"]["claimed_by"]["nullable"] is True
            assert columns["rca_run"]["attempt"]["nullable"] is False
            assert columns["rca_run"]["last_error"]["nullable"] is True
            assert columns["rca_run"]["updated_at"]["nullable"] is False
            assert columns["notification_attempt"]["phase"]["nullable"] is False
            assert columns["notification_attempt"]["source_revision"]["nullable"] is False
            assert columns["notification_attempt"]["available_at"]["nullable"] is False
            assert columns["notification_attempt"]["lease_expires_at"]["nullable"] is True
            assert columns["notification_attempt"]["claim_token"]["nullable"] is True
            assert columns["notification_attempt"]["claimed_by"]["nullable"] is True

            assert "notification_thread" in inspector.get_table_names()
            assert {
                "id",
                "alert_id",
                "run_id",
                "channel",
                "chat_id",
                "provider_message_id",
                "current_phase",
                "content_checksum",
                "created_at",
                "updated_at",
            }.issubset(columns["notification_thread"])
            assert {"run_id", "channel"} in unique_column_sets(
                inspector, "notification_thread"
            )

            backfilled_alert = connection.exec_driver_sql(
                "SELECT last_seen_at, content_hash FROM alert_record WHERE id = 'alert-1'"
            ).one()
            assert backfilled_alert[0] == "2026-09-12T10:00:05Z"
            expected_content_hash = compute_alert_content_hash(
                severity="critical",
                service="sample-service",
                environment="development",
                labels={"service": "sample-service"},
                annotations={"summary": "errors"},
            )
            assert backfilled_alert[1] == expected_content_hash

            backfilled_rca = connection.exec_driver_sql(
                "SELECT available_at, attempt, updated_at FROM rca_run WHERE id = 'run-1'"
            ).one()
            assert backfilled_rca[0] == "2026-09-12T10:01:00Z"
            assert backfilled_rca[1] == 0
            assert backfilled_rca[2] == "2026-09-12T10:01:00Z"

            backfilled_notif = connection.exec_driver_sql(
                """
                SELECT phase, source_revision, available_at
                FROM notification_attempt WHERE id = 'notif-1'
                """
            ).one()
            assert backfilled_notif[0] == "ENRICHMENT"
            assert backfilled_notif[1] == 1
            assert backfilled_notif[2] == "2026-09-12T10:02:00Z"

            rca_indexes = _index_by_name(inspector, "rca_run")
            assert "ix_rca_run_due" in rca_indexes
            assert rca_indexes["ix_rca_run_due"]["column_names"] == [
                "available_at",
                "started_at",
                "id",
            ]
            assert "state = 'QUEUED'" in _index_where_text(rca_indexes["ix_rca_run_due"])

            assert "ix_rca_run_expired_lease" in rca_indexes
            assert rca_indexes["ix_rca_run_expired_lease"]["column_names"] == [
                "lease_expires_at"
            ]
            expired_lease_where = _index_where_text(
                rca_indexes["ix_rca_run_expired_lease"]
            )
            assert "COLLECTING_CONTEXT" in expired_lease_where
            assert "ANALYZING" in expired_lease_where

            notif_indexes = _index_by_name(inspector, "notification_attempt")
            assert "ix_notification_attempt_due" in notif_indexes
            assert notif_indexes["ix_notification_attempt_due"]["column_names"] == [
                "available_at",
                "created_at",
                "id",
            ]
            due_where = _index_where_text(notif_indexes["ix_notification_attempt_due"])
            assert "PENDING" in due_where
            assert "RETRYING" in due_where

            assert "ix_notification_attempt_expired_lease" in notif_indexes
            assert notif_indexes["ix_notification_attempt_expired_lease"][
                "column_names"
            ] == ["lease_expires_at"]
            assert "state = 'SENDING'" in _index_where_text(
                notif_indexes["ix_notification_attempt_expired_lease"]
            )

            migration.downgrade()
            downgraded = inspect(connection)
            assert "notification_thread" not in downgraded.get_table_names()
            assert "last_seen_at" not in _table_columns(connection, "alert_record")
            assert "content_hash" not in _table_columns(connection, "alert_record")
            assert "available_at" not in _table_columns(connection, "rca_run")
            assert "claim_token" not in _table_columns(connection, "rca_run")
            assert "phase" not in _table_columns(connection, "notification_attempt")
            assert "claim_token" not in _table_columns(
                connection, "notification_attempt"
            )
    finally:
        engine.dispose()


def test_durable_scenario_sessions_migration_upgrade_and_downgrade(monkeypatch):
    migration = import_module(
        "aiops_its.migrations.versions.012_durable_scenario_sessions"
    )
    engine = create_engine("sqlite:///:memory:")
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql(
                """
                CREATE TABLE lab_run (
                    id VARCHAR(64) PRIMARY KEY,
                    suite_id VARCHAR(128) NOT NULL,
                    scenario_id VARCHAR(128) NOT NULL,
                    application_id VARCHAR(128) NOT NULL,
                    problem_id VARCHAR(256) NOT NULL,
                    namespace VARCHAR(128) NOT NULL,
                    telemetry_source VARCHAR(128) NOT NULL,
                    environment VARCHAR(64) NOT NULL,
                    execution_mode VARCHAR(32) NOT NULL,
                    baseline_timeout_seconds INTEGER NOT NULL DEFAULT 300,
                    alert_timeout_seconds INTEGER NOT NULL DEFAULT 300,
                    recovery_timeout_seconds INTEGER NOT NULL DEFAULT 300,
                    state VARCHAR(32) NOT NULL,
                    recovery_status VARCHAR(32) NOT NULL,
                    fault_injected BOOLEAN NOT NULL DEFAULT 0,
                    pending_terminal_state VARCHAR(32),
                    runtime_run_id VARCHAR(64),
                    alert_id VARCHAR(64),
                    rca_run_id VARCHAR(64),
                    failure_code VARCHAR(64),
                    created_at DATETIME NOT NULL,
                    updated_at DATETIME NOT NULL,
                    claimed_at DATETIME,
                    transitions JSON NOT NULL
                )
                """
            )
            connection.exec_driver_sql(
                """
                INSERT INTO lab_run (
                    id, suite_id, scenario_id, application_id, problem_id, namespace,
                    telemetry_source, environment, execution_mode, state, recovery_status,
                    fault_injected, created_at, updated_at, transitions
                ) VALUES (
                    'run-1', 'aiopslab', 'hotel-misconfig', 'hotel-reservation',
                    'misconfig-1', 'test-hotel-reservation', 'aiopslab-cluster',
                    'benchmark', 'telemetry', 'QUEUED', 'NOT_REQUIRED',
                    0, '2026-09-14 10:00:00', '2026-09-14 10:00:00', '[]'
                )
                """
            )

            operations = Operations(MigrationContext.configure(connection))
            monkeypatch.setattr(migration, "op", operations)

            migration.upgrade()

            columns = _table_columns(connection, "lab_run")
            assert "mutation_attempted" in columns
            assert "target_generation" in columns
            assert "runtime_session_id" in columns
            assert "lease_name" in columns
            assert "mutation_receipt_name" in columns
            assert columns["mutation_attempted"]["nullable"] is False

            row = connection.exec_driver_sql(
                "SELECT mutation_attempted, target_generation FROM lab_run WHERE id = 'run-1'"
            ).one()
            assert bool(row[0]) is False
            assert row[1] is None

            migration.downgrade()
            downgraded_cols = _table_columns(connection, "lab_run")
            assert "mutation_attempted" not in downgraded_cols
            assert "target_generation" not in downgraded_cols
            assert "runtime_session_id" not in downgraded_cols
            assert "lease_name" not in downgraded_cols
            assert "mutation_receipt_name" not in downgraded_cols
    finally:
        engine.dispose()


def test_014_chat_sessions_migration_upgrade_and_downgrade(monkeypatch):
    migration = import_module(
        "aiops_its.migrations.versions.014_chat_sessions"
    )
    engine = create_engine("sqlite:///:memory:")
    try:
        with engine.begin() as connection:
            # Create prerequisite tables for FK and backfill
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
                    version INTEGER NOT NULL DEFAULT 1,
                    last_seen_at DATETIME NOT NULL,
                    content_hash VARCHAR(64) NOT NULL
                )
                """
            )
            connection.exec_driver_sql(
                """
                CREATE TABLE telegram_chat_target (
                    chat_id BIGINT NOT NULL,
                    user_id BIGINT NOT NULL,
                    target_id VARCHAR(128),
                    updated_at DATETIME NOT NULL,
                    PRIMARY KEY (chat_id, user_id)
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

            # Seed a legacy telegram history message
            connection.exec_driver_sql(
                """
                INSERT INTO telegram_chat_target (chat_id, user_id, target_id, updated_at)
                VALUES (12345, 67890, 'hotel-reservation', '2026-09-14 10:00:00')
                """
            )
            connection.exec_driver_sql(
                """
                INSERT INTO telegram_chat_message (id, chat_id, user_id, role, content, created_at)
                VALUES ('msg-1', 12345, 67890, 'user', 'Xin chào bot', '2026-09-14 10:00:01')
                """
            )

            operations = Operations(MigrationContext.configure(connection))
            monkeypatch.setattr(migration, "op", operations)

            # Upgrade
            migration.upgrade()

            inspector = inspect(connection)
            tables = set(inspector.get_table_names())
            assert "incident_case" in tables
            assert "incident_alert" in tables
            assert "chat_session" in tables
            assert "chat_message" in tables
            assert "chat_run" in tables
            assert "chat_session_event" in tables
            assert "chat_channel_binding" in tables

            # telegram_chat_target has adhoc_session_id
            tg_cols = {c["name"] for c in inspector.get_columns("telegram_chat_target")}
            assert "adhoc_session_id" in tg_cols

            # Backfill verified
            adhoc_session_id = connection.exec_driver_sql(
                "SELECT adhoc_session_id FROM telegram_chat_target WHERE chat_id = 12345 AND user_id = 67890"
            ).scalar_one()
            assert adhoc_session_id is not None

            backfilled_session = connection.exec_driver_sql(
                f"SELECT kind, target_id, title FROM chat_session WHERE id = '{adhoc_session_id}'"
            ).one()
            assert backfilled_session[0] == "ADHOC"
            assert backfilled_session[1] == "hotel-reservation"

            backfilled_message = connection.exec_driver_sql(
                f"SELECT role, content FROM chat_message WHERE session_id = '{adhoc_session_id}'"
            ).one()
            assert backfilled_message[0] == "USER"
            assert backfilled_message[1] == "Xin chào bot"

            # Downgrade
            migration.downgrade()

            downgraded_tables = set(inspect(connection).get_table_names())
            assert "incident_case" not in downgraded_tables
            assert "incident_alert" not in downgraded_tables
            assert "chat_session" not in downgraded_tables
            assert "chat_message" not in downgraded_tables
            assert "chat_run" not in downgraded_tables
            assert "chat_session_event" not in downgraded_tables
            assert "chat_channel_binding" not in downgraded_tables

            tg_cols_after = {c["name"] for c in inspect(connection).get_columns("telegram_chat_target")}
            assert "adhoc_session_id" not in tg_cols_after
    finally:
        engine.dispose()


def test_015_telegram_action_cards_migration_upgrade_and_downgrade(monkeypatch):
    migration = import_module(
        "aiops_its.migrations.versions.015_telegram_action_cards"
    )
    engine = create_engine("sqlite:///:memory:")
    try:
        with engine.begin() as connection:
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
            assert "telegram_action_card" in tables
            assert "telegram_action_callback" in tables

            card_cols = {c["name"] for c in inspector.get_columns("telegram_action_card")}
            assert {
                "id",
                "action_request_id",
                "session_id",
                "chat_id",
                "message_id",
                "desired_action_lock_version",
                "rendered_action_lock_version",
                "delivery_state",
                "claim_token",
            }.issubset(card_cols)

            cb_cols = {c["name"] for c in inspector.get_columns("telegram_action_callback")}
            assert {
                "id",
                "card_id",
                "intent",
                "bound_user_id",
                "expires_at",
                "consumed_at",
                "action_fingerprint_snapshot",
            }.issubset(cb_cols)

            migration.downgrade()

            downgraded_tables = set(inspect(connection).get_table_names())
            assert "telegram_action_callback" not in downgraded_tables
            assert "telegram_action_card" not in downgraded_tables
    finally:
        engine.dispose()


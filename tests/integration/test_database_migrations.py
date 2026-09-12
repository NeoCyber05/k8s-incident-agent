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
from aiops_its.alerts.domain import AlertRecord, AlertStatus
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

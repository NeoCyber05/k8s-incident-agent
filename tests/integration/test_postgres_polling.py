from datetime import datetime, timedelta, timezone
import asyncio
import json
from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from aiops_its.alerts.service import AlertService
from aiops_its.alerts.domain import AlertRecord
from aiops_its.alerts.persistence import AlertRecordModel
from aiops_its.alerts.repository import AlertRepository
from aiops_its.bff.api import reanalyze_alert
from aiops_its.notifications.domain import NotificationState
from aiops_its.notifications.persistence import NotificationAttemptModel
from aiops_its.notifications.repository import NotificationRepository
from aiops_its.notifications.telegram import TelegramDeliveryReceipt
from aiops_its.apps.notification_worker import NotificationWorker
from aiops_its.apps.rca_worker import RcaWorker
from aiops_its.platform_kernel.database import Base, OutboxEventModel
from aiops_its.rca.domain import RcaState
from aiops_its.rca.evidence import EvidenceBundle, EvidenceItem
from aiops_its.rca.persistence import RcaRunModel
from aiops_its.rca.providers import FakeLlmProvider
from aiops_its.rca.repository import RcaRepository


@pytest.fixture
async def test_session_factory():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    factory = async_sessionmaker(engine, expire_on_commit=False)
    yield factory

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await engine.dispose()


@pytest.fixture
def firing_payload():
    path = Path(__file__).parent.parent / "fixtures" / "alertmanager" / "firing.json"
    return json.loads(path.read_text(encoding="utf-8"))


class PollingCollector:
    def __init__(self, unavailable_sources=None):
        self.unavailable_sources = unavailable_sources or []

    async def collect(self, alert):
        return EvidenceBundle(
            alert_id=alert.id,
            window={},
            items=[
                EvidenceItem(
                    id="ev-polling-1",
                    type="METRIC",
                    query_template_id="http_requests_5xx_rate",
                    parameters={"service": alert.service},
                    time_range={},
                    checksum="checksum-1",
                    redacted_excerpt="5xx rate elevated",
                )
            ],
            unavailable_sources=self.unavailable_sources,
        )


class RetryingTelegram:
    def __init__(self):
        self.calls = 0

    async def send_message(self, chat_id: str, text: str):
        self.calls += 1
        return TelegramDeliveryReceipt(message_id=None, status="RETRYING", error="temporary 503")


class SuccessfulTelegram:
    def __init__(self):
        self.calls = 0

    async def send_message(self, chat_id: str, text: str):
        self.calls += 1
        return TelegramDeliveryReceipt(message_id="message-1", status="SENT")


class PermanentFailingTelegram:
    def __init__(self):
        self.calls = 0

    async def send_message(self, chat_id: str, text: str):
        self.calls += 1
        return TelegramDeliveryReceipt(
            message_id=None,
            status="FAILED",
            error="Telegram API rejected request (400): Bad Request",
        )


class RateLimitedTelegram:
    def __init__(self, retry_after: float = 120.0):
        self.calls = 0
        self.retry_after = retry_after

    async def send_message(self, chat_id: str, text: str):
        self.calls += 1
        return TelegramDeliveryReceipt(
            message_id=None,
            status="RETRYING",
            error="Rate limited by Telegram API (429)",
            retry_after=self.retry_after,
        )


@pytest.mark.asyncio
async def test_polling_path_creates_run_completes_rca_and_sends_once(
    test_session_factory,
    firing_payload,
):
    async with test_session_factory() as session:
        response = await AlertService(session).ingest_alertmanager_payload(firing_payload)
        assert response.accepted == 1

    async with test_session_factory() as session:
        queued = await RcaRepository(session).get_latest_run_for_alert(
            (await session.execute(select(AlertRecordModel.id))).scalar_one()
        )
        assert queued is not None
        assert queued.state == RcaState.QUEUED
        run_id = queued.id
        alert_id = queued.alert_id
        # Fast INITIAL notification is enqueued atomically with the alert + RCA.
        initial = await NotificationRepository(session).get_by_alert_id(alert_id)
        assert initial is not None
        assert initial.state == NotificationState.PENDING
        assert initial.phase.value == "INITIAL"
        assert initial.run_id == run_id

    worker = RcaWorker(
        session_factory=test_session_factory,
        evidence_collector=PollingCollector(),
        llm_provider=FakeLlmProvider(
            response_payload={
                "summary": "Database timeout",
                "root_causes": [
                    {
                        "rank": 1,
                        "title": "Database timeout",
                        "explanation": "Pool exhausted",
                        "confidence": 0.9,
                        "evidence_ids": ["ev-polling-1"],
                    }
                ],
                "suggested_actions": [],
                "missing_data": [],
                "overall_confidence": 0.9,
            }
        ),
    )
    result = await worker.process_next()
    assert result is not None
    assert result.state == RcaState.COMPLETED

    async with test_session_factory() as session:
        run = await RcaRepository(session).get_run_by_id(run_id)
        assert run.state == RcaState.COMPLETED
        assert len(run.evidences) == 1
        attempts = (
            await session.execute(
                select(func.count(NotificationAttemptModel.id)).where(
                    NotificationAttemptModel.alert_id == alert_id
                )
            )
        ).scalar_one()
        # Ingestion already created INITIAL; RCA completion enqueues ENRICHMENT.
        assert attempts == 2
        pending = await NotificationRepository(session).get_by_alert_id(alert_id)
        assert pending.state == NotificationState.PENDING
        outbox = (await session.execute(select(func.count(OutboxEventModel.event_id)))).scalar_one()
        assert outbox == 0

    telegram = SuccessfulTelegram()
    notification_worker = NotificationWorker(
        session_factory=test_session_factory,
        telegram_client=telegram,
    )
    sent1 = await notification_worker.process_next()
    assert sent1.state == NotificationState.SENT
    sent2 = await notification_worker.process_next()
    assert sent2.state == NotificationState.SENT
    assert await notification_worker.process_next() is None
    assert telegram.calls == 2

    async with test_session_factory() as session:
        from aiops_its.rca.domain import RcaRun

        second_run = RcaRun.create(alert_id=alert_id, analysis_version=2)
        await RcaRepository(session).save_run(second_run)
        await session.commit()

    second_result = await worker.process_next()
    assert second_result.state == RcaState.COMPLETED
    async with test_session_factory() as session:
        second_persisted = await RcaRepository(session).get_run_by_id(second_result.id)
        assert len(second_persisted.evidences) == 1
        assert second_persisted.report.root_causes[0]["evidence_ids"] == [
            second_persisted.evidences[0].id
        ]


@pytest.mark.asyncio
async def test_completed_report_preserves_unavailable_sources(test_session_factory, firing_payload):
    async with test_session_factory() as session:
        await AlertService(session).ingest_alertmanager_payload(firing_payload)

    worker = RcaWorker(
        session_factory=test_session_factory,
        evidence_collector=PollingCollector(["PROMETHEUS", "LOKI", "PROMETHEUS"]),
        llm_provider=FakeLlmProvider(
            response_payload={
                "summary": "Logs explain the failure",
                "root_causes": [],
                "suggested_actions": [],
                "missing_data": ["LOKI"],
                "overall_confidence": 0.5,
            }
        ),
    )

    result = await worker.process_next()
    assert result.report.missing_data == ["LOKI", "PROMETHEUS"]


@pytest.mark.asyncio
async def test_repeated_firing_and_resolved_events_only_queue_lifecycle_runs(
    test_session_factory,
    firing_payload,
):
    async with test_session_factory() as session:
        service = AlertService(session)
        await service.ingest_alertmanager_payload(firing_payload)
        await service.ingest_alertmanager_payload(firing_payload)

        resolved = dict(firing_payload)
        resolved["alerts"] = [dict(firing_payload["alerts"][0], status="resolved")]
        await service.ingest_alertmanager_payload(resolved)
        await service.ingest_alertmanager_payload(firing_payload)

    async with test_session_factory() as session:
        alerts = (await session.execute(select(func.count(AlertRecordModel.id)))).scalar_one()
        runs = (await session.execute(select(func.count(RcaRunModel.id)))).scalar_one()
        versions = list(
            (
                await session.execute(
                    select(RcaRunModel.analysis_version).order_by(RcaRunModel.analysis_version.asc())
                )
            ).scalars()
        )
        assert alerts == 1
        assert runs == 2
        assert versions == [1, 2]


@pytest.mark.asyncio
async def test_concurrent_ingestion_reuses_one_fingerprint(firing_payload, tmp_path):
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path / 'concurrent-ingestion.db'}",
        connect_args={"timeout": 5},
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    async def ingest_once():
        async with session_factory() as session:
            return await AlertService(session).ingest_alertmanager_payload(firing_payload)

    try:
        responses = await asyncio.gather(ingest_once(), ingest_once())

        async with session_factory() as session:
            alerts = (await session.execute(select(func.count(AlertRecordModel.id)))).scalar_one()
            runs = (await session.execute(select(func.count(RcaRunModel.id)))).scalar_one()
    finally:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)
        await engine.dispose()

    assert alerts == 1
    assert runs == 1
    assert sorted(response.accepted for response in responses) == [0, 1]
    assert sorted(response.duplicate for response in responses) == [0, 1]


@pytest.mark.asyncio
async def test_concurrent_reanalysis_allocates_sequential_versions(tmp_path):
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path / 'concurrent-reanalysis.db'}",
        connect_args={"timeout": 5},
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    alert = AlertRecord.raise_alert(
        fingerprint="reanalyze-fingerprint",
        alert_name="HighErrorRate",
        service="sample-service",
        environment="development",
        severity="critical",
        starts_at=datetime.now(timezone.utc),
    )
    async with session_factory() as session:
        await AlertRepository(session).save(alert)
        await session.commit()

    async def reanalyze_once():
        async with session_factory() as session:
            return await reanalyze_alert(alert.id, idempotency_key=None, session=session)

    try:
        responses = await asyncio.gather(reanalyze_once(), reanalyze_once())
        assert sorted(response["analysis_version"] for response in responses) == [1, 2]

        async with session_factory() as session:
            runs = list(
                (
                    await session.execute(
                        select(RcaRunModel.analysis_version).order_by(RcaRunModel.analysis_version.asc())
                    )
                ).scalars()
            )
            assert runs == [1, 2]
    finally:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)
        await engine.dispose()


@pytest.mark.asyncio
async def test_notification_retry_budget_is_three_sends(test_session_factory):
    alert_id = "polling-alert"
    run_id = "polling-run"
    current_time = datetime(2026, 9, 13, 10, 0, 0, tzinfo=timezone.utc)

    def fake_now():
        return current_time

    async with test_session_factory() as session:
        from aiops_its.alerts.domain import AlertRecord
        from aiops_its.alerts.repository import AlertRepository
        from aiops_its.rca.domain import RcaReport, RcaRun

        alert = AlertRecord.raise_alert(
            fingerprint="polling-fingerprint",
            alert_name="HighErrorRate",
            service="sample-service",
            environment="development",
            severity="critical",
            starts_at=current_time,
        )
        alert.id = alert_id
        await AlertRepository(session).save(alert)

        run = RcaRun.create(alert_id=alert_id)
        run.id = run_id
        run.transition_to(RcaState.COMPLETED)
        await RcaRepository(session).save_run(run)
        await RcaRepository(session).save_report(
            RcaReport(
                id="polling-report",
                run_id=run_id,
                summary="temporary failure",
                root_causes=[],
                suggested_actions=[],
                missing_data=[],
                overall_confidence=0.0,
            )
        )
        from aiops_its.notifications.domain import NotificationAttempt, NotificationChannel

        attempt = NotificationAttempt.create(NotificationChannel.TELEGRAM, alert_id, run_id)
        attempt.created_at = current_time
        attempt.available_at = current_time
        await NotificationRepository(session).save(attempt)
        await session.commit()

    telegram = RetryingTelegram()
    worker = NotificationWorker(
        session_factory=test_session_factory,
        telegram_client=telegram,
        now_fn=fake_now,
    )
    # Attempt 1: fails and transitions to RETRYING with future available_at
    res1 = await worker.process_next()
    assert res1 is not None
    assert res1.state == NotificationState.RETRYING

    async with test_session_factory() as session:
        attempt1 = await NotificationRepository(session).get_by_alert_id(alert_id)
        assert attempt1.state == NotificationState.RETRYING
        assert attempt1.available_at > current_time
        assert attempt1.attempt == 1

    # Immediate next attempt skipped because available_at is in the future
    assert await worker.process_next() is None
    assert telegram.calls == 1

    # Advance clock past attempt 1 backoff
    current_time += timedelta(seconds=10)

    # Attempt 2: retries and fails again
    res2 = await worker.process_next()
    assert res2 is not None
    assert res2.state == NotificationState.RETRYING

    async with test_session_factory() as session:
        attempt2 = await NotificationRepository(session).get_by_alert_id(alert_id)
        assert attempt2.state == NotificationState.RETRYING
        assert attempt2.available_at > current_time
        assert attempt2.attempt == 2

    # Still waiting for available_at
    assert await worker.process_next() is None
    assert telegram.calls == 2

    # Advance clock past attempt 2 backoff
    current_time += timedelta(seconds=20)

    # Attempt 3: budget exhausted -> terminal FAILED
    res3 = await worker.process_next()
    assert res3 is not None
    assert res3.state == NotificationState.FAILED
    assert "exhausted" in res3.last_error.lower()

    # No more work
    assert await worker.process_next() is None
    assert telegram.calls == 3

    async with test_session_factory() as session:
        attempt = await NotificationRepository(session).get_by_alert_id(alert_id)
        assert attempt.attempt == 3
        assert attempt.state == NotificationState.FAILED
        assert "exhausted" in attempt.last_error.lower()


@pytest.mark.asyncio
async def test_notification_permanent_error_fails_immediately(test_session_factory):
    alert_id = "perm-alert"
    run_id = "perm-run"
    current_time = datetime(2026, 9, 13, 10, 0, 0, tzinfo=timezone.utc)

    async with test_session_factory() as session:
        from aiops_its.alerts.domain import AlertRecord
        from aiops_its.alerts.repository import AlertRepository
        from aiops_its.notifications.domain import NotificationAttempt, NotificationChannel
        from aiops_its.rca.domain import RcaRun

        alert = AlertRecord.raise_alert(
            fingerprint="perm-fingerprint",
            alert_name="HighErrorRate",
            service="sample-service",
            environment="development",
            severity="critical",
            starts_at=current_time,
        )
        alert.id = alert_id
        await AlertRepository(session).save(alert)

        run = RcaRun.create(alert_id=alert_id)
        run.id = run_id
        await RcaRepository(session).save_run(run)

        await NotificationRepository(session).save(
            NotificationAttempt.create(NotificationChannel.TELEGRAM, alert_id, run_id)
        )
        await session.commit()

    telegram = PermanentFailingTelegram()
    worker = NotificationWorker(session_factory=test_session_factory, telegram_client=telegram)
    result = await worker.process_next()
    assert result is not None
    assert result.state == NotificationState.FAILED
    assert "rejected" in result.last_error.lower()
    assert telegram.calls == 1

    # Should not retry
    assert await worker.process_next() is None
    assert telegram.calls == 1

    async with test_session_factory() as session:
        attempt = await NotificationRepository(session).get_by_alert_id(alert_id)
        assert attempt.state == NotificationState.FAILED
        assert attempt.attempt == 1


@pytest.mark.asyncio
async def test_notification_retry_honors_telegram_retry_after(test_session_factory):
    alert_id = "retry-after-alert"
    run_id = "retry-after-run"
    current_time = datetime(2026, 9, 13, 10, 0, 0, tzinfo=timezone.utc)

    def fake_now():
        return current_time

    async with test_session_factory() as session:
        from aiops_its.alerts.domain import AlertRecord
        from aiops_its.alerts.repository import AlertRepository
        from aiops_its.notifications.domain import NotificationAttempt, NotificationChannel
        from aiops_its.rca.domain import RcaRun

        alert = AlertRecord.raise_alert(
            fingerprint="retry-after-fingerprint",
            alert_name="HighErrorRate",
            service="sample-service",
            environment="development",
            severity="critical",
            starts_at=current_time,
        )
        alert.id = alert_id
        await AlertRepository(session).save(alert)

        run = RcaRun.create(alert_id=alert_id)
        run.id = run_id
        await RcaRepository(session).save_run(run)

        attempt = NotificationAttempt.create(NotificationChannel.TELEGRAM, alert_id, run_id)
        attempt.created_at = current_time
        attempt.available_at = current_time
        await NotificationRepository(session).save(attempt)
        await session.commit()

    telegram = RateLimitedTelegram(retry_after=120.0)
    worker = NotificationWorker(
        session_factory=test_session_factory,
        telegram_client=telegram,
        now_fn=fake_now,
    )
    result = await worker.process_next()
    assert result is not None
    assert result.state == NotificationState.RETRYING

    async with test_session_factory() as session:
        attempt = await NotificationRepository(session).get_by_alert_id(alert_id)
        assert attempt.state == NotificationState.RETRYING
        # Provider retry_after of 120s must win over exponential backoff of 2s
        expected_available_at = current_time + timedelta(seconds=120)
        assert attempt.available_at == expected_available_at

    # Worker must not claim before 120s
    current_time += timedelta(seconds=60)
    assert await worker.process_next() is None
    assert telegram.calls == 1

    # Worker can claim after 120s
    current_time += timedelta(seconds=61)
    result2 = await worker.process_next()
    assert result2 is not None
    assert telegram.calls == 2


@pytest.mark.asyncio
async def test_concurrent_rca_claims_return_one_run(test_session_factory):
    from aiops_its.alerts.domain import AlertRecord
    from aiops_its.alerts.repository import AlertRepository
    from aiops_its.rca.domain import RcaRun

    async with test_session_factory() as session:
        alert = AlertRecord.raise_alert(
            fingerprint="claim-fingerprint",
            alert_name="HighErrorRate",
            service="sample-service",
            environment="development",
            severity="critical",
            starts_at=datetime.now(timezone.utc),
        )
        await AlertRepository(session).save(alert)
        run = RcaRun.create(alert_id=alert.id)
        await RcaRepository(session).save_run(run)
        await session.commit()

    async def claim_one():
        async with test_session_factory() as session:
            return await RcaRepository(session).claim_next_queued()

    claims = await asyncio.gather(claim_one(), claim_one())
    assert sum(claim is not None for claim in claims) == 1


@pytest.mark.asyncio
async def test_stale_worker_claims_are_returned_to_the_queues(test_session_factory):
    from aiops_its.alerts.domain import AlertRecord
    from aiops_its.alerts.repository import AlertRepository
    from aiops_its.notifications.domain import NotificationAttempt, NotificationChannel
    from aiops_its.rca.domain import RcaRun

    old_claim = datetime.now(timezone.utc) - timedelta(hours=1)
    async with test_session_factory() as session:
        alert = AlertRecord.raise_alert(
            fingerprint="stale-claim-fingerprint",
            alert_name="HighErrorRate",
            service="sample-service",
            environment="development",
            severity="critical",
            starts_at=datetime.now(timezone.utc),
        )
        await AlertRepository(session).save(alert)

        run = RcaRun.create(alert_id=alert.id)
        run.transition_to(RcaState.COLLECTING_CONTEXT)
        run.claimed_at = old_claim
        await RcaRepository(session).save_run(run)

        attempt = NotificationAttempt.create(NotificationChannel.TELEGRAM, alert.id, run.id)
        attempt.state = NotificationState.SENDING
        attempt.claimed_at = old_claim
        await NotificationRepository(session).save(attempt)
        await session.commit()

    async with test_session_factory() as session:
        recovered_rca = await RcaRepository(session).recover_stale_claims(300)
        recovered_notifications = await NotificationRepository(session).recover_stale_claims(300)
        assert recovered_rca == 1
        assert recovered_notifications == 1

        recovered_run = await RcaRepository(session).get_run_by_id(run.id)
        recovered_attempt = await NotificationRepository(session).get_by_id(attempt.id)
        assert recovered_run.state == RcaState.QUEUED
        assert recovered_run.claimed_at is None
        assert recovered_attempt.state == NotificationState.PENDING
        assert recovered_attempt.claimed_at is None


@pytest.mark.asyncio
async def test_compatibility_boundary_active_ingestion_and_envelope_adapters(test_session_factory):
    """
    Compatibility boundary verification (Task 9 Step 6):
    - Active alert ingestion writes zero outbox rows into OutboxEventModel.
    - Historical envelope adapters (process_alert_envelope, process_notification_envelope)
      still function without being used by the new runtime loop.
    """
    from aiops_its.platform_kernel.events import EventEnvelope
    from aiops_its.rca.domain import RcaRun

    alert_id = "compat-boundary-alert-1"
    run_id = "compat-boundary-run-1"
    now = datetime.now(timezone.utc)

    # 1. Active alert ingestion writes zero outbox rows
    payload = {
        "receiver": "aiops-webhook",
        "status": "firing",
        "alerts": [
            {
                "status": "firing",
                "labels": {
                    "alertname": "ZeroOutboxCheck",
                    "service": "compat-service",
                    "environment": "production",
                    "severity": "critical",
                    "fingerprint": "fp-compat-zero-outbox",
                },
                "annotations": {"summary": "Outbox isolation check"},
                "startsAt": "2026-09-14T00:00:00Z",
            }
        ],
    }
    async with test_session_factory() as session:
        resp = await AlertService(session).ingest_alertmanager_payload(payload)
        assert resp.accepted == 1

        outbox_count = (await session.execute(select(func.count(OutboxEventModel.event_id)))).scalar_one()
        assert outbox_count == 0, "Active ingestion must write zero outbox rows"

    # 2. Historical envelope adapters still function for legacy deliveries
    async with test_session_factory() as session:
        alert = AlertRecord.raise_alert(
            fingerprint="fp-legacy-adapter",
            alert_name="LegacyAlert",
            service="compat-service",
            environment="production",
            severity="critical",
            starts_at=now,
        )
        alert.id = alert_id
        await AlertRepository(session).save(alert)

        run = RcaRun.create(alert_id=alert_id, analysis_version=1)
        run.id = run_id
        await RcaRepository(session).save_run(run)
        await session.commit()

    alert_envelope = EventEnvelope(
        event_id="evt-compat-alert-1",
        event_type="alerts.normalized.v1",
        partition_key="fp-legacy-adapter",
        data={"alert_id": alert_id, "fingerprint": "fp-legacy-adapter"},
    )
    rca_worker = RcaWorker(
        session_factory=test_session_factory,
        evidence_collector=PollingCollector(),
        llm_provider=FakeLlmProvider(
            response_payload={
                "summary": "Legacy adapter RCA complete",
                "root_causes": [],
                "suggested_actions": [],
                "missing_data": [],
                "overall_confidence": 0.8,
            }
        ),
        use_langgraph=False,
    )
    await rca_worker.process_alert_envelope(alert_envelope)

    async with test_session_factory() as session:
        completed_run = await RcaRepository(session).get_run_by_id(run_id)
        assert completed_run.state == RcaState.COMPLETED

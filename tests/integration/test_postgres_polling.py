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
        assert attempts == 1
        pending = await NotificationRepository(session).get_by_alert_id(alert_id)
        assert pending.state == NotificationState.PENDING
        outbox = (await session.execute(select(func.count(OutboxEventModel.event_id)))).scalar_one()
        assert outbox == 0

    telegram = SuccessfulTelegram()
    notification_worker = NotificationWorker(
        session_factory=test_session_factory,
        telegram_client=telegram,
    )
    sent = await notification_worker.process_next()
    assert sent.state == NotificationState.SENT
    assert await notification_worker.process_next() is None
    assert telegram.calls == 1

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
            starts_at=datetime.now(timezone.utc),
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

        await NotificationRepository(session).save(
            NotificationAttempt.create(NotificationChannel.TELEGRAM, alert_id, run_id)
        )
        await session.commit()

    telegram = RetryingTelegram()
    worker = NotificationWorker(session_factory=test_session_factory, telegram_client=telegram)
    assert (await worker.process_next()).state == NotificationState.RETRYING
    assert (await worker.process_next()).state == NotificationState.RETRYING
    assert (await worker.process_next()).state == NotificationState.FAILED
    assert await worker.process_next() is None
    assert telegram.calls == 3

    async with test_session_factory() as session:
        attempt = await NotificationRepository(session).get_by_alert_id(alert_id)
        assert attempt.attempt == 3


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

from datetime import datetime, timezone
import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from k8s_incident_agent.alerts.domain import AlertRecord
from k8s_incident_agent.alerts.repository import AlertRepository
from k8s_incident_agent.alerts.service import AlertService
from k8s_incident_agent.apps.notification_worker import NotificationWorker
from k8s_incident_agent.apps.rca_worker import RcaWorker
from k8s_incident_agent.notifications.domain import NotificationState
from k8s_incident_agent.notifications.repository import NotificationRepository
from k8s_incident_agent.notifications.telegram import TelegramDeliveryReceipt
from k8s_incident_agent.platform_kernel.database import Base, OutboxEventModel
from k8s_incident_agent.platform_kernel.events import EventEnvelope
from k8s_incident_agent.rca.domain import RcaReport, RcaRun, RcaState
from k8s_incident_agent.rca.evidence import EvidenceBundle, EvidenceItem
from k8s_incident_agent.rca.providers import FakeLlmProvider
from k8s_incident_agent.rca.repository import RcaRepository


class FailingLlmProvider:
    async def analyze(self, alert, bundle, feedback=None):
        raise RuntimeError("LLM Provider Timeout (504 Gateway Timeout)")


class RateLimitedTelegramBot:
    async def send_message(self, chat_id: str, text: str) -> TelegramDeliveryReceipt:
        return TelegramDeliveryReceipt(message_id=None, status="RETRYING", error="Rate limited (429)")


class PartialCollector:
    def __init__(self, mode: str):
        self.mode = mode

    async def collect(self, alert):
        if self.mode == "prom_only":
            return EvidenceBundle(
                alert_id=alert.id,
                window={"start": "2026-08-26T10:00:00Z", "end": "2026-08-26T10:10:00Z"},
                items=[
                    EvidenceItem(
                        id="ev-metric-http_requests_5xx_rate",
                        type="METRIC",
                        query_template_id="http_requests_5xx_rate",
                        parameters={"service": alert.service},
                        time_range={"start": "2026-08-26T10:00:00Z", "end": "2026-08-26T10:10:00Z"},
                        checksum="chk-m1",
                        redacted_excerpt="5xx rate elevated",
                    )
                ],
                unavailable_sources=["LOKI"],
            )
        elif self.mode == "loki_only":
            return EvidenceBundle(
                alert_id=alert.id,
                window={"start": "2026-08-26T10:00:00Z", "end": "2026-08-26T10:10:00Z"},
                items=[
                    EvidenceItem(
                        id="ev-log-error_logs",
                        type="LOG",
                        query_template_id="error_logs",
                        parameters={"service": alert.service},
                        time_range={"start": "2026-08-26T10:00:00Z", "end": "2026-08-26T10:10:00Z"},
                        checksum="chk-l1",
                        redacted_excerpt="Timeout connecting to DB",
                    )
                ],
                unavailable_sources=["PROMETHEUS"],
            )
        else:  # both_down
            return EvidenceBundle(
                alert_id=alert.id,
                window={"start": "2026-08-26T10:00:00Z", "end": "2026-08-26T10:10:00Z"},
                items=[],
                unavailable_sources=["PROMETHEUS", "LOKI"],
            )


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


@pytest.mark.asyncio
async def test_both_observability_sources_down_leads_to_insufficient_data(test_session_factory):
    alert_id = "alert-fail-1"
    async with test_session_factory() as session:
        alert = AlertRecord.raise_alert(
            fingerprint="fp-f1",
            alert_name="HighErrorRate",
            service="sample-service",
            environment="development",
            severity="critical",
            starts_at=datetime.now(timezone.utc),
        )
        alert.id = alert_id
        await AlertRepository(session).save(alert)
        await session.commit()

    envelope = EventEnvelope(
        event_id="evt-f1",
        event_type="alerts.normalized.v1",
        partition_key="fp-f1",
        data={"alert_id": alert_id, "fingerprint": "fp-f1"},
    )

    collector = PartialCollector(mode="both_down")
    worker = RcaWorker(
        session_factory=test_session_factory,
        evidence_collector=collector,
        llm_provider=FakeLlmProvider(response_payload={}),
    )

    await worker.process_alert_envelope(envelope)

    async with test_session_factory() as session:
        rca_repo = RcaRepository(session)
        run = await rca_repo.get_latest_run_for_alert(alert_id)
        assert run.state == RcaState.INSUFFICIENT_DATA


@pytest.mark.asyncio
async def test_llm_failure_sets_failed_state_without_losing_alert(test_session_factory):
    alert_id = "alert-fail-2"
    async with test_session_factory() as session:
        alert = AlertRecord.raise_alert(
            fingerprint="fp-f2",
            alert_name="HighErrorRate",
            service="sample-service",
            environment="development",
            severity="critical",
            starts_at=datetime.now(timezone.utc),
        )
        alert.id = alert_id
        await AlertRepository(session).save(alert)
        await session.commit()

    envelope = EventEnvelope(
        event_id="evt-f2",
        event_type="alerts.normalized.v1",
        partition_key="fp-f2",
        data={"alert_id": alert_id, "fingerprint": "fp-f2"},
    )

    collector = PartialCollector(mode="prom_only")
    worker = RcaWorker(
        session_factory=test_session_factory,
        evidence_collector=collector,
        llm_provider=FailingLlmProvider(),
    )

    await worker.process_alert_envelope(envelope)

    async with test_session_factory() as session:
        alert_repo = AlertRepository(session)
        rca_repo = RcaRepository(session)

        # Alert still intact
        alert = await alert_repo.get_by_id(alert_id)
        assert alert is not None

        # RCA state is FAILED
        run = await rca_repo.get_latest_run_for_alert(alert_id)
        assert run.state == RcaState.FAILED
        assert "504" in str(run.error_code)


@pytest.mark.asyncio
async def test_telegram_rate_limit_sets_retrying_state(test_session_factory):
    alert_id = "alert-fail-3"
    run_id = "run-fail-3"

    async with test_session_factory() as session:
        alert = AlertRecord.raise_alert(
            fingerprint="fp-f3",
            alert_name="HighErrorRate",
            service="sample-service",
            environment="development",
            severity="critical",
            starts_at=datetime.now(timezone.utc),
        )
        alert.id = alert_id
        await AlertRepository(session).save(alert)

        run = RcaRun.create(alert_id=alert_id, analysis_version=1)
        run.id = run_id
        run.transition_to(RcaState.COMPLETED)
        await RcaRepository(session).save_run(run)

        report = RcaReport(
            id="rep-f3",
            run_id=run_id,
            summary="High error rate issue",
            root_causes=[{"rank": 1, "title": "DB timeout", "explanation": "Pool limit", "confidence": 0.8, "evidence_ids": ["ev-1"]}],
            suggested_actions=[],
            missing_data=[],
            overall_confidence=0.8,
        )
        await RcaRepository(session).save_report(report)
        await session.commit()

    envelope = EventEnvelope(
        event_id="evt-f3",
        event_type="notifications.requested.v1",
        partition_key=alert_id,
        data={"alert_id": alert_id, "run_id": run_id},
    )

    worker = NotificationWorker(
        session_factory=test_session_factory,
        telegram_client=RateLimitedTelegramBot(),
    )

    await worker.process_notification_envelope(envelope)

    async with test_session_factory() as session:
        notif_repo = NotificationRepository(session)
        notif = await notif_repo.get_by_alert_id(alert_id)
        assert notif is not None
        assert notif.state == NotificationState.RETRYING
        assert notif.attempt == 1


@pytest.mark.asyncio
async def test_active_alert_ingestion_writes_zero_outbox_rows(test_session_factory):
    """
    Compatibility boundary:
    Active alert ingestion path commits AlertRecord, queued RcaRun, and INITIAL attempt atomically.
    It must write ZERO rows into the historical alert_outbox_events table.
    """
    payload = {
        "receiver": "aiops-webhook",
        "status": "firing",
        "alerts": [
            {
                "status": "firing",
                "labels": {
                    "alertname": "CompatibilityCheckAlert",
                    "service": "order-service",
                    "environment": "staging",
                    "severity": "critical",
                    "fingerprint": "fp-compat-boundary-1",
                },
                "annotations": {
                    "summary": "Check that outbox remains completely untouched",
                },
                "startsAt": "2026-09-14T00:00:00Z",
            }
        ],
    }

    async with test_session_factory() as session:
        service = AlertService(session)
        resp = await service.ingest_alertmanager_payload(payload)
        assert resp.accepted == 1

    async with test_session_factory() as session:
        # Outbox table must have 0 rows
        outbox_count = (await session.execute(select(func.count(OutboxEventModel.event_id)))).scalar_one()
        assert outbox_count == 0, "Active ingestion must write zero rows to outbox"


@pytest.mark.asyncio
async def test_queue_driven_llm_failure_sets_failed_state_with_fencing(test_session_factory):
    """
    Queue-driven failure handling:
    When LLM provider fails during RcaWorker.process_next(), RcaRun is marked FAILED,
    redacted error is recorded, alert record is preserved, and transaction completes with fencing.
    """
    alert_id = "alert-queue-fail-1"
    run_id = "run-queue-fail-1"
    now = datetime.now(timezone.utc)

    async with test_session_factory() as session:
        alert = AlertRecord.raise_alert(
            fingerprint="fp-queue-fail-1",
            alert_name="HighLatency",
            service="payment-service",
            environment="production",
            severity="critical",
            starts_at=now,
        )
        alert.id = alert_id
        await AlertRepository(session).save(alert)

        run = RcaRun.create(alert_id=alert_id, analysis_version=1)
        run.id = run_id
        run.available_at = now
        await RcaRepository(session).save_run(run)
        await session.commit()

    collector = PartialCollector(mode="prom_only")
    worker = RcaWorker(
        session_factory=test_session_factory,
        evidence_collector=collector,
        llm_provider=FailingLlmProvider(),
        use_langgraph=False,
    )

    result = await worker.process_next()
    assert result is not None
    assert result.state == RcaState.FAILED

    async with test_session_factory() as session:
        # Alert preserved
        alert_db = await AlertRepository(session).get_by_id(alert_id)
        assert alert_db is not None

        # Run FAILED with error code and token cleared
        run_db = await RcaRepository(session).get_run_by_id(run_id)
        assert run_db.state == RcaState.FAILED
        assert run_db.claim_token is None
        assert run_db.lease_expires_at is None
        assert "504" in str(run_db.error_code)


@pytest.mark.asyncio
async def test_queue_driven_telegram_failure_schedules_retry_with_fencing(test_session_factory):
    """
    Queue-driven failure handling:
    When Telegram fails with 429 rate limit during NotificationWorker.process_next(),
    NotificationAttempt transitions to RETRYING with future available_at and claim token cleared.
    """
    alert_id = "alert-queue-fail-2"
    run_id = "run-queue-fail-2"
    now = datetime.now(timezone.utc)

    async with test_session_factory() as session:
        alert = AlertRecord.raise_alert(
            fingerprint="fp-queue-fail-2",
            alert_name="HighLatency",
            service="payment-service",
            environment="production",
            severity="critical",
            starts_at=now,
        )
        alert.id = alert_id
        await AlertRepository(session).save(alert)

        run = RcaRun.create(alert_id=alert_id, analysis_version=1)
        run.id = run_id
        run.transition_to(RcaState.COMPLETED)
        await RcaRepository(session).save_run(run)

        from k8s_incident_agent.notifications.domain import NotificationAttempt, NotificationChannel, NotificationPhase

        attempt = NotificationAttempt.create(
            channel=NotificationChannel.TELEGRAM,
            alert_id=alert_id,
            run_id=run_id,
            phase=NotificationPhase.INITIAL,
            source_revision=1,
            template_version="v1",
        )
        attempt.available_at = now
        await NotificationRepository(session).save(attempt)
        await session.commit()
        attempt_id = attempt.id

    worker = NotificationWorker(
        session_factory=test_session_factory,
        telegram_client=RateLimitedTelegramBot(),
    )

    result = await worker.process_next()
    assert result is not None
    assert result.state == NotificationState.RETRYING

    async with test_session_factory() as session:
        att = await NotificationRepository(session).get_by_id(attempt_id)
        assert att.state == NotificationState.RETRYING
        assert att.attempt == 1
        assert att.claim_token is None
        assert att.lease_expires_at is None
        assert att.available_at > now

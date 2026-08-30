from datetime import datetime, timezone
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from aiops_its.alerts.domain import AlertRecord
from aiops_its.alerts.repository import AlertRepository
from aiops_its.apps.notification_worker import NotificationWorker
from aiops_its.apps.rca_worker import RcaWorker
from aiops_its.notifications.domain import NotificationState
from aiops_its.notifications.repository import NotificationRepository
from aiops_its.notifications.telegram import TelegramDeliveryReceipt
from aiops_its.platform_kernel.database import Base
from aiops_its.platform_kernel.events import EventEnvelope
from aiops_its.rca.domain import RcaReport, RcaRun, RcaState
from aiops_its.rca.evidence import EvidenceBundle, EvidenceItem
from aiops_its.rca.providers import FakeLlmProvider
from aiops_its.rca.repository import RcaRepository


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

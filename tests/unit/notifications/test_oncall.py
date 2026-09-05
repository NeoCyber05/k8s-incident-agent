from datetime import datetime, timezone

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from aiops_its.alerts.domain import AlertRecord
from aiops_its.alerts.repository import AlertRepository
from aiops_its.notifications.domain import NotificationAttempt, NotificationChannel, NotificationState
from aiops_its.notifications.oncall import OnCallDeliveryReceipt, format_oncall_payload
from aiops_its.notifications.repository import NotificationRepository
from aiops_its.notifications.service import NotificationService
from aiops_its.platform_kernel.database import Base
from aiops_its.rca.domain import RcaReport, RcaRun, RcaState
from aiops_its.rca.repository import RcaRepository
from aiops_its.platform_kernel.config import settings
from aiops_its.providers.contracts import ProviderError, ProviderErrorCode


class FakeOnCallClient:
    def __init__(self):
        self.calls = []

    async def send_incident(self, alert, report) -> OnCallDeliveryReceipt:
        self.calls.append((alert, report))
        return OnCallDeliveryReceipt(event_id="oncall-event-1", status="SENT")


class RetryableGateway:
    async def invoke(self, capability, operation, input, context):
        raise ProviderError(
            provider_id="oncall",
            code=ProviderErrorCode.UNAVAILABLE,
            message="gateway unavailable",
            retryable=True,
        )


@pytest.fixture
async def session_factory():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    yield factory
    await engine.dispose()


async def _seed_completed_run(session_factory):
    alert_id = "alert-oncall-1"
    run_id = "run-oncall-1"
    async with session_factory() as session:
        alert = AlertRecord.raise_alert(
            fingerprint="fp-oncall-1",
            alert_name="HighErrorRate",
            service="checkout-api",
            environment="production",
            severity="critical",
            starts_at=datetime.now(timezone.utc),
        )
        alert.id = alert_id
        await AlertRepository(session).save(alert)

        run = RcaRun.create(alert_id=alert_id)
        run.id = run_id
        run.transition_to(RcaState.COMPLETED)
        await RcaRepository(session).save_run(run)
        report = RcaReport(
            id="report-oncall-1",
            run_id=run_id,
            summary="Database connection pool exhausted",
            root_causes=[
                {
                    "rank": 1,
                    "title": "DB pool exhaustion",
                    "explanation": "Connections were not released",
                    "confidence": 0.92,
                    "evidence_ids": ["ev-1"],
                }
            ],
            suggested_actions=[
                {"priority": 1, "action": "Inspect pool leak", "reason": "Reduce saturation", "risk": "LOW"}
            ],
            missing_data=[],
            overall_confidence=0.92,
        )
        await RcaRepository(session).save_report(report)
        await session.commit()
    return alert_id, run_id


@pytest.mark.asyncio
async def test_oncall_attempt_is_delivered_and_deduplicated(session_factory):
    alert_id, run_id = await _seed_completed_run(session_factory)
    client = FakeOnCallClient()
    service = NotificationService(session_factory=session_factory, oncall_client=client)

    first = await service.dispatch_notification(
        alert_id=alert_id,
        run_id=run_id,
        channel=NotificationChannel.ONCALL,
    )
    second = await service.dispatch_notification(
        alert_id=alert_id,
        run_id=run_id,
        channel=NotificationChannel.ONCALL,
    )

    assert first.state == NotificationState.SENT
    assert second.state == NotificationState.SENT
    assert first.provider_message_id == "oncall-event-1"
    assert len(client.calls) == 1


@pytest.mark.asyncio
async def test_oncall_payload_is_structured_and_vendor_neutral(session_factory):
    alert_id, run_id = await _seed_completed_run(session_factory)
    async with session_factory() as session:
        alert = await AlertRepository(session).get_by_id(alert_id)
        run = await RcaRepository(session).get_run_by_id(run_id)

    payload = format_oncall_payload(alert, run.report)
    assert payload["event_type"] == "aiops-its.rca.completed.v1"
    assert payload["alert"]["service"] == "checkout-api"
    assert payload["rca"]["root_causes"][0]["title"] == "DB pool exhaustion"
    assert payload["links"]["details"].endswith(f"/alerts/{alert_id}")


@pytest.mark.asyncio
async def test_gateway_retryable_error_keeps_notification_retrying(session_factory, monkeypatch):
    monkeypatch.setattr(settings, "PROVIDER_GATEWAY_ENABLED", True)
    alert_id, run_id = await _seed_completed_run(session_factory)
    service = NotificationService(
        session_factory=session_factory,
        provider_gateway=RetryableGateway(),
    )

    attempt = await service.dispatch_notification(
        alert_id=alert_id,
        run_id=run_id,
        channel=NotificationChannel.ONCALL,
    )

    assert attempt.state == NotificationState.RETRYING
    assert attempt.last_error == "gateway unavailable"

from datetime import datetime, timezone
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from aiops_its.alerts.domain import AlertRecord
from aiops_its.alerts.repository import AlertRepository
from aiops_its.apps.api import create_app
from aiops_its.notifications.domain import NotificationAttempt, NotificationChannel
from aiops_its.notifications.repository import NotificationRepository
from aiops_its.platform_kernel.database import Base
from aiops_its.rca.domain import RcaReport, RcaRun, RcaState
from aiops_its.rca.repository import RcaRepository
from aiops_its.rca.trace import (
    TraceEventDraft,
    TraceEventKind,
    TraceEventStatus,
    TraceRecorder,
)


@pytest.fixture
async def app_client_and_session():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    app = create_app(session_factory=session_factory)

    with TestClient(app) as client:
        yield client, session_factory

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await engine.dispose()


@pytest.mark.asyncio
async def test_alert_query_and_detail(app_client_and_session):
    client, session_factory = app_client_and_session

    # Seed alert, completed RCA, and notification
    alert_id = "alert-q-1"
    async with session_factory() as session:
        alert = AlertRecord.raise_alert(
            fingerprint="fp-q-1",
            alert_name="HighErrorRate",
            service="sample-service",
            environment="development",
            severity="critical",
            starts_at=datetime.now(timezone.utc),
        )
        alert.id = alert_id
        await AlertRepository(session).save(alert)

        run = RcaRun.create(alert_id=alert_id, analysis_version=1)
        run.transition_to(RcaState.COMPLETED)
        run.provider = "gemini/gemini-2.0-flash"
        await RcaRepository(session).save_run(run)

        trace_recorder = TraceRecorder()
        trace_recorder.record(TraceEventDraft(
            phase="collect",
            kind=TraceEventKind.OBSERVATION,
            status=TraceEventStatus.COMPLETED,
            observation_summary="Database pool saturation observed",
            evidence_ids=["ev-1"],
        ))
        report = RcaReport(
            id="rep-q-1",
            run_id=run.id,
            summary="High 5xx errors due to DB pool exhaustion",
            root_causes=[{"rank": 1, "title": "DB Pool Exhaustion", "explanation": "Connections timed out", "confidence": 0.95, "evidence_ids": ["ev-1"]}],
            suggested_actions=[{"priority": 1, "action": "Check connections", "reason": "Diagnostic", "risk": "LOW"}],
            missing_data=[],
            overall_confidence=0.95,
            trace_events=trace_recorder.events,
        )
        await RcaRepository(session).save_report(report)

        notif = NotificationAttempt.create(
            channel=NotificationChannel.TELEGRAM,
            alert_id=alert_id,
            run_id=run.id,
        )
        notif.mark_sent("tg-msg-999")
        await NotificationRepository(session).save(notif)

        await session.commit()
        run_id = run.id

    # 1. Test alert list
    list_resp = client.get("/api/v1/alerts")
    assert list_resp.status_code == 200
    list_data = list_resp.json()
    assert list_data["total"] >= 1
    assert list_data["items"][0]["id"] == alert_id

    # 2. Test alert detail
    detail_resp = client.get(f"/api/v1/alerts/{alert_id}")
    assert detail_resp.status_code == 200
    detail_data = detail_resp.json()
    assert detail_data["id"] == alert_id
    assert detail_data["latest_rca"] is not None
    assert detail_data["latest_rca"]["state"] == "COMPLETED"
    assert detail_data["latest_rca"]["report"]["trace_events"][0]["sequence"] == 1
    assert detail_data["latest_rca"]["report"]["trace_events"][0]["evidence_ids"] == ["ev-1"]
    assert detail_data["notification"] is not None
    assert detail_data["notification"]["channel"] == "TELEGRAM"
    assert detail_data["notification"]["state"] == "SENT"
    assert detail_data["notifications"]
    assert detail_data["notifications"][0]["channel"] == "TELEGRAM"
    assert detail_data["incident"] is None

    # 3. Test RCA run detail
    rca_resp = client.get(f"/api/v1/rca-runs/{run_id}")
    assert rca_resp.status_code == 200
    rca_data = rca_resp.json()
    assert rca_data["id"] == run_id
    assert rca_data["report"]["overall_confidence"] == 0.95
    assert rca_data["report"]["trace_events"][0]["sequence"] == 1
    assert rca_data["report"]["trace_events"][0]["kind"] == "observation"

    # 4. Test reanalyze
    reanalyze_resp = client.post(f"/api/v1/alerts/{alert_id}/reanalyze")
    assert reanalyze_resp.status_code == 202
    assert reanalyze_resp.json()["analysis_version"] == 2


@pytest.mark.asyncio
async def test_alert_cursor_keeps_received_at_and_id_sort_order(app_client_and_session):
    _, session_factory = app_client_and_session
    newest_at = datetime(2026, 8, 27, 10, 0, tzinfo=timezone.utc)
    oldest_at = datetime(2026, 8, 26, 10, 0, tzinfo=timezone.utc)

    async with session_factory() as session:
        newest = AlertRecord.raise_alert(
            fingerprint="cursor-newest",
            alert_name="HighErrorRate",
            service="sample-service",
            environment="development",
            severity="critical",
            starts_at=newest_at,
        )
        newest.id = "a-newest"
        newest.received_at = newest_at

        oldest = AlertRecord.raise_alert(
            fingerprint="cursor-oldest",
            alert_name="HighErrorRate",
            service="sample-service",
            environment="development",
            severity="critical",
            starts_at=oldest_at,
        )
        oldest.id = "z-oldest"
        oldest.received_at = oldest_at

        await AlertRepository(session).save(newest)
        await AlertRepository(session).save(oldest)
        await session.commit()

        first_page, next_cursor, total = await AlertRepository(session).list_alerts(limit=1)
        second_page, second_cursor, second_total = await AlertRepository(session).list_alerts(
            limit=1,
            cursor=next_cursor,
        )

    assert total == second_total == 2
    assert [alert.id for alert in first_page] == ["a-newest"]
    assert next_cursor == "a-newest"
    assert [alert.id for alert in second_page] == ["z-oldest"]
    assert second_cursor is None

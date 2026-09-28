from datetime import datetime, timezone
import json
from pathlib import Path
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from aiops_its.alerts.domain import AlertRecord
from aiops_its.alerts.events import AlertRaisedV1
from aiops_its.alerts.repository import AlertRepository
from aiops_its.apps.rca_worker import RcaWorker
from aiops_its.platform_kernel.database import Base
from aiops_its.platform_kernel.events import EventEnvelope
from aiops_its.rca.domain import EvidenceReference, RcaRun, RcaState
from aiops_its.rca.evidence import EvidenceBundle, EvidenceItem
from aiops_its.rca.providers import FakeLlmProvider
from aiops_its.rca.repository import RcaRepository
from aiops_its.rca.service import RcaService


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
def valid_llm_json():
    path = Path(__file__).parent.parent / "fixtures" / "llm" / "valid_rca.json"
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


class MockCollector:
    async def collect(self, alert):
        return EvidenceBundle(
            alert_id=alert.id,
            window={"start": "2026-08-26T10:00:00Z", "end": "2026-08-26T10:10:00Z"},
            items=[
                EvidenceItem(
                    id="ev-metric-http_requests_5xx_rate",
                    type="METRIC",
                    query_template_id="http_requests_5xx_rate",
                    parameters={"service": "sample-service"},
                    time_range={"start": "2026-08-26T10:00:00Z", "end": "2026-08-26T10:10:00Z"},
                    checksum="chk-1",
                    redacted_excerpt="5xx rate is elevated",
                ),
                EvidenceItem(
                    id="ev-log-error_logs",
                    type="LOG",
                    query_template_id="error_logs",
                    parameters={"service": "sample-service"},
                    time_range={"start": "2026-08-26T10:00:00Z", "end": "2026-08-26T10:10:00Z"},
                    checksum="chk-2",
                    redacted_excerpt="Timeout error connecting to DB",
                ),
            ],
            unavailable_sources=[],
        )


@pytest.mark.asyncio
async def test_rca_worker_processes_alert_event(test_session_factory, valid_llm_json):
    # 1. Prepare alert in DB
    alert_id = "alert-w-1"
    async with test_session_factory() as session:
        alert = AlertRecord.raise_alert(
            fingerprint="fp-w-1",
            alert_name="HighErrorRate",
            service="sample-service",
            environment="development",
            severity="critical",
            starts_at=datetime.now(timezone.utc),
        )
        alert.id = alert_id
        await AlertRepository(session).save(alert)
        await session.commit()

    envelope = EventEnvelope[AlertRaisedV1](
        event_id="evt-w-1",
        event_type="alerts.normalized.v1",
        partition_key="fp-w-1",
        data=AlertRaisedV1(
            alert_id=alert_id,
            fingerprint="fp-w-1",
            alert_name="HighErrorRate",
            service="sample-service",
            environment="development",
            severity="critical",
            starts_at=datetime.now(timezone.utc),
        ),
    )

    collector = MockCollector()
    fake_llm = FakeLlmProvider(response_payload=valid_llm_json)

    worker = RcaWorker(
        session_factory=test_session_factory,
        evidence_collector=collector,
        llm_provider=fake_llm,
    )

    await worker.process_alert_envelope(envelope)

    # Verify RCA Run is COMPLETED
    async with test_session_factory() as session:
        rca_repo = RcaRepository(session)
        run = await rca_repo.get_latest_run_for_alert(alert_id)
        assert run is not None
        assert run.state == RcaState.COMPLETED
        assert run.report is not None
        assert len(run.evidences) == 2


@pytest.mark.asyncio
async def test_rca_trace_steps_are_visible_before_the_run_completes(test_session_factory, valid_llm_json):
    from aiops_its.rca.live_trace import RcaTraceRepository

    alert_id = "alert-live-trace-1"
    async with test_session_factory() as session:
        alert = AlertRecord.raise_alert(
            fingerprint="fp-live-trace-1",
            alert_name="HighErrorRate",
            service="sample-service",
            environment="development",
            severity="critical",
            starts_at=datetime.now(timezone.utc),
        )
        alert.id = alert_id
        await AlertRepository(session).save(alert)

        run = RcaRun.create(alert_id=alert_id, analysis_version=1)
        await RcaRepository(session).save_run(run)
        await session.commit()
        run_id = run.id

    collector = MockCollector()
    fake_llm = FakeLlmProvider(response_payload=valid_llm_json)

    service = RcaService(
        session_factory=test_session_factory,
        evidence_collector=collector,
        llm_provider=fake_llm,
    )

    await service.analyze_run(run_id)

    async with test_session_factory() as session:
        live = await RcaTraceRepository(session).list_for_run(run_id)
    assert live, "trace steps must be persisted live, not only inside the final report"
    assert [event["sequence"] for event in live] == sorted(event["sequence"] for event in live)

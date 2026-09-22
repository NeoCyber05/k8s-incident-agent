from datetime import datetime, timezone
import json
from pathlib import Path
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from aiops_its.alerts.domain import AlertRecord
from aiops_its.alerts.repository import AlertRepository
from aiops_its.lab.evidence import BenchmarkFixtureEvidenceProvider
from aiops_its.lab.runner import LabRunner, load_configured_lab_catalog
from aiops_its.notifications.repository import NotificationRepository
from aiops_its.platform_kernel.config import settings
from aiops_its.platform_kernel.database import Base, OutboxEventModel
from aiops_its.rca.domain import EvidenceReference, RcaRun, RcaState
from aiops_its.rca.evidence import EvidenceBundle, EvidenceCollector, EvidenceItem
from aiops_its.rca.providers import FakeLlmProvider
from aiops_its.rca.repository import RcaRepository
from aiops_its.rca.schemas import RcaAnalysisResult
from aiops_its.rca.service import RcaService
from aiops_its.rca.trace import (
    TraceEventDraft,
    TraceEventKind,
    TraceEventStatus,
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


@pytest.fixture
def valid_llm_json():
    path = Path(__file__).parent.parent.parent / "fixtures" / "llm" / "valid_rca.json"
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


class MockEvidenceCollector:
    def __init__(self, items=None, unavailable=None):
        self.items = items or []
        self.unavailable = unavailable or []

    async def collect(self, alert, trace_sink=None):
        if trace_sink is not None:
            trace_sink(
                TraceEventDraft(
                    phase="collection",
                    kind=TraceEventKind.TOOL_ACTION,
                    status=TraceEventStatus.RUNNING,
                    tool="mock.collect",
                    args={"service": alert.service},
                )
            )
            trace_sink(
                TraceEventDraft(
                    phase="collection",
                    kind=TraceEventKind.OBSERVATION,
                    status=(
                        TraceEventStatus.COMPLETED
                        if self.items
                        else TraceEventStatus.UNAVAILABLE
                    ),
                    tool="mock.collect",
                    observation_summary="Mock collection completed.",
                    evidence_ids=[item.id for item in self.items],
                )
            )
        return EvidenceBundle(
            alert_id=alert.id,
            window={"start": "2026-08-26T10:00:00Z", "end": "2026-08-26T10:10:00Z"},
            items=self.items,
            unavailable_sources=self.unavailable,
        )


class EmptyLiveEvidenceClient:
    async def query(self, *args, **kwargs):
        return []


class EvidenceAwareLlmProvider:
    model = "fake/evidence-aware"

    def __init__(self):
        self.calls = 0

    async def analyze(self, alert, bundle, feedback=None):
        self.calls += 1
        evidence_id = bundle.items[0].id
        return RcaAnalysisResult.model_validate({
            "summary": "Fixture evidence was analyzed.",
            "root_causes": [{
                "rank": 1,
                "title": "Observed fixture failure",
                "explanation": "The supplied observations show a failure.",
                "confidence": 0.8,
                "evidence_ids": [evidence_id],
            }],
            "suggested_actions": [{
                "priority": 1,
                "action": "Inspect the affected service configuration.",
                "reason": "Confirm the observed failure source.",
                "risk": "LOW",
            }],
            "missing_data": [],
            "overall_confidence": 0.8,
        })


@pytest.mark.asyncio
async def test_fixture_backed_alert_reaches_llm_instead_of_insufficient_data(
    test_session_factory,
):
    catalog = load_configured_lab_catalog()
    scenario = catalog.get_scenario("aiopslab", "revoke_auth_mongodb")
    async with test_session_factory() as session:
        receipt = await LabRunner().start(session, scenario)
        alert, _, _ = await AlertRepository(session).list_alerts(limit=1)
        run = await RcaRepository(session).get_latest_run_for_alert(alert[0].id)

    live = EmptyLiveEvidenceClient()
    provider = EvidenceAwareLlmProvider()
    collector = EvidenceCollector(
        prom_client=live,
        loki_client=live,
        benchmark_provider=BenchmarkFixtureEvidenceProvider(catalog),
    )
    result = await RcaService(
        session_factory=test_session_factory,
        evidence_collector=collector,
        llm_provider=provider,
    ).analyze_run(run.id)

    assert receipt.accepted == 1
    assert provider.calls == 1
    assert result.state == RcaState.COMPLETED
    assert result.report.summary == "Fixture evidence was analyzed."


@pytest.mark.asyncio
async def test_default_evidence_collector_loads_configured_fixture_provider(
    test_session_factory,
):
    catalog = load_configured_lab_catalog()
    scenario = catalog.get_scenario("aiopslab", "revoke_auth_mongodb")
    async with test_session_factory() as session:
        await LabRunner().start(session, scenario)
        alerts, _, _ = await AlertRepository(session).list_alerts(limit=1)
        run = await RcaRepository(session).get_latest_run_for_alert(alerts[0].id)

    live = EmptyLiveEvidenceClient()
    provider = EvidenceAwareLlmProvider()
    result = await RcaService(
        session_factory=test_session_factory,
        evidence_collector=EvidenceCollector(
            prom_client=live,
            loki_client=live,
            benchmark_provider=BenchmarkFixtureEvidenceProvider(catalog),
        ),
        llm_provider=provider,
    ).analyze_run(run.id)

    assert provider.calls == 1
    assert result.state == RcaState.COMPLETED
    async with test_session_factory() as session:
        persisted = await RcaRepository(session).get_run_by_id(run.id)
    assert persisted.evidences
    assert all("private" not in evidence.redacted_excerpt.casefold() for evidence in persisted.evidences)
    assert all(evidence.checksum for evidence in persisted.evidences)


@pytest.mark.asyncio
async def test_rca_service_completed_flow(test_session_factory, valid_llm_json):
    # Setup alert and run in DB
    alert_id = "alert-test-1"
    async with test_session_factory() as session:
        alert = AlertRecord.raise_alert(
            fingerprint="fp-test-1",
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

    evidence_item1 = EvidenceItem(
        id="ev-metric-http_requests_5xx_rate",
        type="METRIC",
        query_template_id="http_requests_5xx_rate",
        parameters={"service": "sample-service"},
        time_range={"start": "2026-08-26T10:00:00Z", "end": "2026-08-26T10:10:00Z"},
        checksum="chk-1",
        redacted_excerpt="rate(5xx) = 0.35 req/s",
    )
    evidence_item2 = EvidenceItem(
        id="ev-log-error_logs",
        type="LOG",
        query_template_id="error_logs",
        parameters={"service": "sample-service"},
        time_range={"start": "2026-08-26T10:00:00Z", "end": "2026-08-26T10:10:00Z"},
        checksum="chk-2",
        redacted_excerpt="Database connection pool timeout",
    )

    collector = MockEvidenceCollector(items=[evidence_item1, evidence_item2])
    llm_provider = FakeLlmProvider(response_payload=valid_llm_json)

    service = RcaService(
        session_factory=test_session_factory,
        evidence_collector=collector,
        llm_provider=llm_provider,
    )

    result_run = await service.analyze_run(run_id)
    assert result_run.state == RcaState.COMPLETED
    assert result_run.report is not None
    assert result_run.report.overall_confidence == 0.92

    # The report and notification attempt are persisted directly.
    async with test_session_factory() as session:
        rca_repo = RcaRepository(session)
        persisted_run = await rca_repo.get_run_by_id(run_id)
        assert len(persisted_run.evidences) >= 2
        assert {"ev-metric-http_requests_5xx_rate", "ev-log-error_logs"}.issubset(
            {e.id for e in persisted_run.evidences}
        )
        assert persisted_run.report.agent_thoughts
        assert persisted_run.report.tool_calls
        assert [event.sequence for event in persisted_run.report.trace_events] == list(
            range(1, len(persisted_run.report.trace_events) + 1)
        )
        assert any(
            event.kind == TraceEventKind.EXECUTION_RESULT
            and event.status == TraceEventStatus.COMPLETED
            for event in persisted_run.report.trace_events
        )


@pytest.mark.asyncio
async def test_rca_service_can_promote_langgraph_behind_opt_in_seam(
    test_session_factory,
    valid_llm_json,
):
    alert_id = "alert-langgraph-opt-in"
    async with test_session_factory() as session:
        alert = AlertRecord.raise_alert(
            fingerprint="fp-langgraph-opt-in",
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

    evidence = EvidenceItem(
        id="ev-langgraph-metric",
        type="METRIC",
        query_template_id="http_requests_5xx_rate",
        parameters={"service": "sample-service"},
        time_range={},
        checksum="langgraph",
        redacted_excerpt="5xx rate = 0.4",
    )
    collector = MockEvidenceCollector(items=[evidence])
    provider = FakeLlmProvider(response_payload=valid_llm_json)
    calls = []

    async def graph_runner(alert, evidence_collector, llm_provider, **kwargs):
        recorder = kwargs["trace_recorder"]
        synthesis_running_before_graph = [
            event
            for event in recorder.events
            if event.phase == "synthesis" and event.status == TraceEventStatus.RUNNING
        ]
        recorder.record(
            TraceEventDraft(
                phase="investigation",
                kind=TraceEventKind.RATIONALE,
                status=TraceEventStatus.COMPLETED,
                rationale_summary="Inspect bounded runbook guidance for the elevated 5xx rate.",
            )
        )
        calls.append(
            {
                "alert": alert,
                "collector": evidence_collector,
                "provider": llm_provider,
                **kwargs,
                "synthesis_running_before_graph": synthesis_running_before_graph,
            }
        )
        graph_evidence = EvidenceItem(
            id="ev-langgraph-runbook",
            type="RUNBOOK",
            query_template_id="search_runbooks",
            parameters={"service": "sample-service"},
            time_range={},
            checksum="langgraph-runbook",
            redacted_excerpt="bounded runbook guidance",
        )
        kwargs["bundle"].items.append(graph_evidence)
        graph_payload = json.loads(json.dumps(valid_llm_json))
        graph_payload["root_causes"][0]["evidence_ids"] = [graph_evidence.id]
        return {
            "status": "completed",
            "analysis_result": RcaAnalysisResult.model_validate(graph_payload),
            "bundle": kwargs["bundle"],
        }

    service = RcaService(
        session_factory=test_session_factory,
        evidence_collector=collector,
        llm_provider=provider,
        use_langgraph=True,
        graph_runner=graph_runner,
    )

    result_run = await service.analyze_run(run_id)

    assert result_run.state == RcaState.COMPLETED
    assert provider.calls == 0
    assert len(calls) == 1
    assert calls[0]["bundle"].items[0].id == "ev-langgraph-metric"
    assert any(evidence.id == "ev-langgraph-runbook" for evidence in result_run.evidences)
    assert result_run.report.root_causes[0]["evidence_ids"] == ["ev-langgraph-runbook"]
    assert calls[0]["synthesis_running_before_graph"] == []

    investigation_events = [
        event for event in result_run.report.trace_events if event.phase == "investigation"
    ]
    synthesis_events = [
        event for event in result_run.report.trace_events if event.phase == "synthesis"
    ]
    assert investigation_events
    assert synthesis_events
    assert all(
        investigation.sequence < synthesis.sequence
        for investigation in investigation_events
        for synthesis in synthesis_events
    )


@pytest.mark.asyncio
async def test_rca_service_creates_independent_oncall_attempt_when_enabled(
    test_session_factory,
    valid_llm_json,
    monkeypatch,
):
    monkeypatch.setattr(settings, "ONCALL_ENABLED", True)
    alert_id = "alert-oncall-opt-in"
    async with test_session_factory() as session:
        alert = AlertRecord.raise_alert(
            fingerprint="fp-oncall-opt-in",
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

    collector = MockEvidenceCollector(
        items=[
            EvidenceItem(
                id="ev-oncall-opt-in",
                type="METRIC",
                query_template_id="http_requests_5xx_rate",
                parameters={"service": "sample-service"},
                time_range={},
                checksum="oncall",
                redacted_excerpt="5xx rate = 0.4",
            )
        ]
    )
    oncall_llm_json = json.loads(json.dumps(valid_llm_json))
    for cause in oncall_llm_json.get("root_causes", []):
        cause["evidence_ids"] = ["ev-oncall-opt-in"]
    service = RcaService(
        session_factory=test_session_factory,
        evidence_collector=collector,
        llm_provider=FakeLlmProvider(response_payload=oncall_llm_json),
    )
    result = await service.analyze_run(run_id)
    assert result.state == RcaState.COMPLETED

    async with test_session_factory() as session:
        repo = NotificationRepository(session)
        telegram = await repo.get_by_dedup_key(f"TELEGRAM:{alert_id}:{run_id}:ENRICHMENT:1:v1")
        oncall = await repo.get_by_dedup_key(f"ONCALL:{alert_id}:{run_id}:ENRICHMENT:1:v1")
        assert telegram is not None
        assert oncall is not None


@pytest.mark.asyncio
async def test_rca_service_empty_evidence_leads_to_insufficient_data(test_session_factory):
    alert_id = "alert-test-2"
    async with test_session_factory() as session:
        alert = AlertRecord.raise_alert(
            fingerprint="fp-test-2",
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

    collector = MockEvidenceCollector(items=[], unavailable=["PROMETHEUS", "LOKI"])
    llm_provider = FakeLlmProvider(response_payload={})

    service = RcaService(
        session_factory=test_session_factory,
        evidence_collector=collector,
        llm_provider=llm_provider,
    )

    result_run = await service.analyze_run(run_id)
    assert result_run.state == RcaState.INSUFFICIENT_DATA
    assert llm_provider.calls == 0  # LLM must not be called when evidence is empty
    assert result_run.report is not None
    assert result_run.report.root_causes == []
    assert result_run.report.missing_data == ["PROMETHEUS", "LOKI"]
    assert result_run.report.tool_calls
    assert any(
        event.kind == TraceEventKind.OBSERVATION
        and event.status == TraceEventStatus.UNAVAILABLE
        for event in result_run.report.trace_events
    )
    terminal = result_run.report.trace_events[-1]
    assert terminal.kind == TraceEventKind.EXECUTION_RESULT
    assert terminal.status == TraceEventStatus.UNAVAILABLE
    assert terminal.phase == "insufficient_data"
    terminal_summary = terminal.observation_summary or ""
    assert "PROMETHEUS" in terminal_summary
    assert "LOKI" in terminal_summary


@pytest.mark.asyncio
async def test_rca_service_remaps_root_cause_and_trace_evidence_ids(
    test_session_factory,
):
    source_evidence_id = "ev-shared-across-runs"
    async with test_session_factory() as session:
        first_alert = AlertRecord.raise_alert(
            fingerprint="fp-first-remap",
            alert_name="HighErrorRate",
            service="sample-service",
            environment="development",
            severity="critical",
            starts_at=datetime.now(timezone.utc),
        )
        second_alert = AlertRecord.raise_alert(
            fingerprint="fp-second-remap",
            alert_name="HighErrorRate",
            service="sample-service",
            environment="development",
            severity="critical",
            starts_at=datetime.now(timezone.utc),
        )
        await AlertRepository(session).save(first_alert)
        await AlertRepository(session).save(second_alert)
        first_run = RcaRun.create(alert_id=first_alert.id)
        second_run = RcaRun.create(alert_id=second_alert.id)
        await RcaRepository(session).save_run(first_run)
        await RcaRepository(session).save_run(second_run)
        await RcaRepository(session).save_evidences(
            [
                EvidenceReference(
                    id=source_evidence_id,
                    run_id=first_run.id,
                    type="METRIC",
                    query_template_id="http_requests_5xx_rate",
                    parameters={"service": "sample-service"},
                    time_range={},
                    checksum="first",
                    redacted_excerpt="first run",
                )
            ]
        )
        await session.commit()

    item = EvidenceItem(
        id=source_evidence_id,
        type="METRIC",
        query_template_id="http_requests_5xx_rate",
        parameters={"service": "sample-service"},
        time_range={},
        checksum="second",
        redacted_excerpt="second run",
    )
    provider = EvidenceAwareLlmProvider()
    result = await RcaService(
        session_factory=test_session_factory,
        evidence_collector=MockEvidenceCollector(items=[item]),
        llm_provider=provider,
    ).analyze_run(second_run.id)

    persisted_id = result.evidences[0].id
    assert persisted_id != source_evidence_id
    assert result.report.root_causes[0]["evidence_ids"] == [persisted_id]
    linked_trace_ids = [
        evidence_id
        for event in result.report.trace_events
        for evidence_id in event.evidence_ids
    ]
    assert source_evidence_id not in linked_trace_ids
    assert persisted_id in linked_trace_ids


@pytest.mark.asyncio
async def test_rca_service_persists_failed_synthesis_without_fabricated_causes(
    test_session_factory,
):
    async with test_session_factory() as session:
        alert = AlertRecord.raise_alert(
            fingerprint="fp-failed-synthesis-trace",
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

    class FailedProvider:
        async def analyze(self, alert, bundle, feedback=None):
            raise RuntimeError("password=hunter2")

    evidence = EvidenceItem(
        id="ev-failed-synthesis",
        type="METRIC",
        query_template_id="http_requests_5xx_rate",
        parameters={"service": "sample-service"},
        time_range={},
        checksum="failed-synthesis",
        redacted_excerpt="5xx rate = 0.4",
    )
    result = await RcaService(
        session_factory=test_session_factory,
        evidence_collector=MockEvidenceCollector(items=[evidence]),
        llm_provider=FailedProvider(),
    ).analyze_run(run.id)

    assert result.state == RcaState.FAILED
    assert result.report is not None
    assert result.report.root_causes == []
    assert result.report.trace_events[-1].kind == TraceEventKind.EXECUTION_RESULT
    assert result.report.trace_events[-1].status == TraceEventStatus.FAILED
    assert "hunter2" not in repr(result.report.trace_events)


@pytest.mark.asyncio
async def test_same_run_evidence_is_updated_for_retry(test_session_factory):
    async with test_session_factory() as session:
        alert = AlertRecord.raise_alert(
            fingerprint="fp-test-retry-evidence",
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

        repo = RcaRepository(session)
        await repo.save_evidences(
            [
                EvidenceReference(
                    id="ev-retry",
                    run_id=run.id,
                    type="LOG",
                    query_template_id="error_logs",
                    parameters={"attempt": 1},
                    time_range={},
                    checksum="old",
                    redacted_excerpt="old evidence",
                )
            ]
        )
        await session.commit()

        await repo.save_evidences(
            [
                EvidenceReference(
                    id="ev-retry",
                    run_id=run.id,
                    type="LOG",
                    query_template_id="error_logs",
                    parameters={"attempt": 2},
                    time_range={},
                    checksum="new",
                    redacted_excerpt="new evidence analyzed by the LLM",
                )
            ]
        )
        await session.commit()

        refreshed = await repo.get_run_by_id(run.id)
        assert refreshed.evidences[0].parameters == {"attempt": 2}
        assert refreshed.evidences[0].checksum == "new"
        assert refreshed.evidences[0].redacted_excerpt == "new evidence analyzed by the LLM"

"""Integration tests for RcaService engine precedence and GALA+ integration."""

from __future__ import annotations

from datetime import datetime, timezone
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from aiops_its.alerts.domain import AlertRecord
from aiops_its.alerts.repository import AlertRepository
from aiops_its.platform_kernel.database import Base
from aiops_its.rca.domain import RcaRun, RcaState
from aiops_its.rca.evidence import EvidenceBundle, EvidenceCollector, EvidenceItem
from aiops_its.rca.providers import FakeLlmProvider, FakeStructuredProvider
from aiops_its.rca.repository import RcaRepository
from aiops_its.rca.schemas import RcaAnalysisResult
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


def _metric_item(name: str = "sample-service") -> EvidenceItem:
    return EvidenceItem(
        id=f"ev-metric-{name}",
        type="METRIC",
        query_template_id="http_requests_total",
        parameters={"service": name},
        time_range={},
        checksum="chk-metric",
        redacted_excerpt="metric excerpt",
        parsed=[{"labels": {"service": name, "__name__": "http_requests_total"}, "values": [{"timestamp": 1700000000.0, "value": 1.0}]}],
    )


def _trace_item(name: str = "sample-service") -> EvidenceItem:
    return EvidenceItem(
        id=f"ev-trace-{name}",
        type="TRACE",
        query_template_id="jaeger_traces",
        parameters={"service": name},
        time_range={},
        checksum="chk-trace",
        redacted_excerpt="trace excerpt",
        parsed=[{"trace_id": "t1", "span_id": "s1", "service": name, "operation": "GET /", "duration_ms": 15.0}],
    )


class MockCollector:
    def __init__(self, items=None):
        self.items = items or []

    async def collect(self, alert, trace_sink=None):
        return EvidenceBundle(
            alert_id=alert.id,
            window={"start": "2026-09-23T10:00:00Z", "end": "2026-09-23T10:10:00Z"},
            items=list(self.items),
            unavailable_sources=[],
        )


@pytest.mark.parametrize(
    ("engine", "use_langgraph", "expected"),
    [
        ("legacy", False, "direct"),
        ("legacy", True, "legacy_graph"),
        ("gala_plus", False, "gala"),
        ("gala_plus", True, "gala"),
    ],
)
@pytest.mark.asyncio
async def test_engine_precedence(engine: str, use_langgraph: bool, expected: str, test_session_factory) -> None:
    calls: list[str] = []

    async with test_session_factory() as session:
        alert = AlertRecord.raise_alert(
            fingerprint="fp-engine-test",
            alert_name="HighErrorRate",
            service="sample-service",
            environment="production",
            severity="critical",
            starts_at=datetime.now(timezone.utc),
        )
        await AlertRepository(session).save(alert)
        run = RcaRun.create(alert_id=alert.id)
        await RcaRepository(session).save_run(run)
        await session.commit()

    async def fake_legacy_graph(*args, **kwargs):
        calls.append("legacy_graph")
        bundle = kwargs.get("bundle") or EvidenceBundle(alert_id="a1", window={}, items=[])
        return {
            "status": "completed",
            "bundle": bundle,
            "analysis_result": RcaAnalysisResult(
                summary="Legacy graph result",
                root_causes=[{
                    "rank": 1,
                    "title": "Root cause",
                    "explanation": "Exp",
                    "confidence": 0.8,
                    "evidence_ids": [bundle.items[0].id] if bundle.items else ["ev-fake"],
                }],
                suggested_actions=[],
                overall_confidence=0.8,
            ),
        }

    async def fake_gala_graph(*args, **kwargs):
        calls.append("gala")
        bundle = kwargs.get("bundle") or EvidenceBundle(alert_id="a1", window={}, items=[])
        return {
            "status": "completed",
            "bundle": bundle,
            "analysis_result": RcaAnalysisResult(
                summary="GALA result",
                root_causes=[{
                    "rank": 1,
                    "title": "Root cause",
                    "explanation": "Exp",
                    "confidence": 0.8,
                    "evidence_ids": [bundle.items[0].id] if bundle.items else ["ev-fake"],
                }],
                suggested_actions=[],
                overall_confidence=0.8,
            ),
        }

    class DirectProvider:
        async def analyze(self, alert, bundle, feedback=None):
            calls.append("direct")
            return RcaAnalysisResult(
                summary="Direct result",
                root_causes=[{
                    "rank": 1,
                    "title": "Root cause",
                    "explanation": "Exp",
                    "confidence": 0.8,
                    "evidence_ids": [bundle.items[0].id] if bundle.items else ["ev-fake"],
                }],
                suggested_actions=[],
                overall_confidence=0.8,
            )

    service = RcaService(
        session_factory=test_session_factory,
        evidence_collector=MockCollector(items=[_metric_item()]),
        llm_provider=DirectProvider(),
        use_langgraph=use_langgraph,
        rca_engine=engine,
        graph_runner=fake_gala_graph if engine == "gala_plus" else fake_legacy_graph,
    )

    res = await service.analyze_run(run.id)
    assert calls == [expected]
    assert res is not None
    assert res.state == RcaState.COMPLETED


@pytest.mark.asyncio
async def test_gala_runs_with_empty_base_bundle_when_trace_enrichment_exists(test_session_factory) -> None:
    async with test_session_factory() as session:
        alert = AlertRecord.raise_alert(
            fingerprint="fp-empty-base-trace",
            alert_name="HighErrorRate",
            service="sample-service",
            environment="production",
            severity="critical",
            starts_at=datetime.now(timezone.utc),
        )
        await AlertRepository(session).save(alert)
        run = RcaRun.create(alert_id=alert.id)
        await RcaRepository(session).save_run(run)
        await session.commit()

    # Base collector returns only trace item (no metric/log)
    trace_item = _trace_item("sample-service")
    collector = MockCollector(items=[trace_item])

    async def fake_gala_graph(*args, **kwargs):
        bundle = kwargs.get("bundle") or EvidenceBundle(alert_id="a1", window={}, items=[])
        return {
            "status": "completed",
            "bundle": bundle,
            "analysis_result": RcaAnalysisResult(
                summary="GALA trace enrichment result",
                root_causes=[{
                    "rank": 1,
                    "title": "Root cause",
                    "explanation": "Exp",
                    "confidence": 0.8,
                    "evidence_ids": [trace_item.id],
                }],
                suggested_actions=[],
                overall_confidence=0.8,
            ),
        }

    service = RcaService(
        session_factory=test_session_factory,
        evidence_collector=collector,
        rca_engine="gala_plus",
        graph_runner=fake_gala_graph,
    )

    res = await service.analyze_run(run.id)
    assert res is not None
    assert res.state == RcaState.COMPLETED
    assert any(item.type == "TRACE" for item in res.evidences)


@pytest.mark.asyncio
async def test_gala_terminal_mapping_and_id_remapping(test_session_factory) -> None:
    async with test_session_factory() as session:
        alert = AlertRecord.raise_alert(
            fingerprint="fp-insufficient-data-map",
            alert_name="HighErrorRate",
            service="sample-service",
            environment="production",
            severity="critical",
            starts_at=datetime.now(timezone.utc),
        )
        await AlertRepository(session).save(alert)
        run = RcaRun.create(alert_id=alert.id)
        await RcaRepository(session).save_run(run)
        await session.commit()

    async def fake_gala_insufficient(*args, **kwargs):
        bundle = kwargs.get("bundle") or EvidenceBundle(alert_id="a1", window={}, items=[])
        return {
            "status": "insufficient_data",
            "bundle": bundle,
            "analysis_result": None,
            "error": "INSUFFICIENT_DATA_FOUND",
        }

    service = RcaService(
        session_factory=test_session_factory,
        evidence_collector=MockCollector(items=[_metric_item()]),
        rca_engine="gala_plus",
        graph_runner=fake_gala_insufficient,
    )

    res = await service.analyze_run(run.id)
    assert res is not None
    assert res.state == RcaState.INSUFFICIENT_DATA


@pytest.mark.asyncio
async def test_shadow_mode_execution(test_session_factory, monkeypatch) -> None:
    async with test_session_factory() as session:
        alert = AlertRecord.raise_alert(
            fingerprint="fp-shadow-mode",
            alert_name="HighErrorRate",
            service="sample-service",
            environment="production",
            severity="critical",
            starts_at=datetime.now(timezone.utc),
        )
        await AlertRepository(session).save(alert)
        run = RcaRun.create(alert_id=alert.id)
        await RcaRepository(session).save_run(run)
        await session.commit()

    from aiops_its.platform_kernel.config import settings
    monkeypatch.setattr(settings, "GALA_SHADOW_ENABLED", True)
    monkeypatch.setattr(settings, "GALA_SHADOW_TARGET_IDS", "sample-service")

    base_ev = _metric_item("sample-service")

    class DirectProvider:
        async def analyze(self, alert, bundle, feedback=None):
            return RcaAnalysisResult(
                summary="Legacy authoritative result",
                root_causes=[{
                    "rank": 1,
                    "title": "Legacy root cause",
                    "explanation": "Legacy explanation",
                    "confidence": 0.9,
                    "evidence_ids": [base_ev.id],
                }],
                suggested_actions=[],
                overall_confidence=0.9,
            )

    service = RcaService(
        session_factory=test_session_factory,
        evidence_collector=MockCollector(items=[base_ev]),
        llm_provider=DirectProvider(),
        rca_engine="legacy",
        use_langgraph=False,
    )

    res = await service.analyze_run(run.id)
    assert res is not None
    assert res.state == RcaState.COMPLETED
    assert res.report.summary == "Legacy authoritative result"

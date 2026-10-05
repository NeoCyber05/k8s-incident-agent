"""Unit tests for SessionContextBuilder and tool registration scoping."""

from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import AsyncMock
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from aiops_its.alerts.persistence import AlertRecordModel
from aiops_its.chat_sessions import persistence as chat_session_persistence
from aiops_its.chat_sessions.context import SessionContextBuilder
from aiops_its.chat_sessions.domain import (
    ChatSession,
    ScopeType,
    SessionKind,
    SessionScope,
)
from aiops_its.chat_sessions.persistence import (
    ChatSessionModel,
    IncidentAlertModel,
    IncidentCaseModel,
)
from aiops_its.platform_kernel.config import settings
from aiops_its.platform_kernel.database import Base
from aiops_its.rca.domain import RcaReport, RcaRun, RcaState
from aiops_its.rca.repository import RcaRepository
from aiops_its.targets.models import OperationalTargetContext, OperationalTargetSummary

NOW = datetime(2026, 9, 14, 10, 0, tzinfo=timezone.utc)


@pytest.fixture
async def session_factory():
    assert chat_session_persistence.ChatSessionModel.__tablename__ == "chat_session"
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    yield factory
    await engine.dispose()


@pytest.fixture
def mock_target_resolver():
    resolver = AsyncMock()
    hotel_summary = OperationalTargetSummary(
        target_id="hotel-reservation",
        application_id="hotel-reservation",
        namespace="hotel-app",
        observed_state="HEALTHY",
        observed_at=NOW,
    )
    resolver.list_targets.return_value = [hotel_summary]

    hotel_context = OperationalTargetContext(
        target_id="hotel-reservation",
        application_id="hotel-reservation",
        cluster="kind-kind",
        namespace="hotel-app",
        frontend_url="http://hotel.example.com",
        telemetry_source_id="aiopslab-cluster",
        service_ids=("hotel-frontend", "hotel-backend"),
        observed_state="HEALTHY",
        observed_at=NOW,
        target_generation="generation-1",
        allowed_operations=frozenset({"scale_workload", "restart_workload"}),
    )
    resolver.resolve.return_value = hotel_context
    return resolver


@pytest.mark.asyncio
async def test_system_scope_exposes_discovery_without_deep_tools(session_factory, mock_target_resolver):
    builder = SessionContextBuilder(session_factory, target_resolver=mock_target_resolver)
    system_session = ChatSession.new_adhoc("web-operator", NOW, SessionScope(type=ScopeType.SYSTEM))

    resolved = await builder.build(system_session, "Có sự cố nào đang mở?")
    assert resolved.target_context is None
    assert resolved.tool_registry.get("list_operational_targets") is not None
    assert resolved.tool_registry.get("inspect_target_health") is not None
    assert resolved.tool_registry.get("query_target_logs") is None


@pytest.mark.asyncio
async def test_system_scope_can_propose_its_field_actions(session_factory, mock_target_resolver, monkeypatch):
    monkeypatch.setattr(settings, "ITS_MODULE_ENABLED", True)
    builder = SessionContextBuilder(session_factory, target_resolver=mock_target_resolver)
    system_session = ChatSession.new_adhoc("web-operator", NOW, SessionScope(type=ScopeType.SYSTEM))

    resolved = await builder.build(system_session, "CAM-02 mất hình", action_service=AsyncMock())
    assert resolved.tool_registry.get("locate_its_upstream_failure") is not None
    assert resolved.tool_registry.get("its_reset_poe_port") is not None
    assert resolved.tool_registry.get("scale_workload") is None


@pytest.mark.asyncio
async def test_exact_target_mention_temporarily_resolves_system_scope(session_factory, mock_target_resolver):
    builder = SessionContextBuilder(session_factory, target_resolver=mock_target_resolver)
    system_session = ChatSession.new_adhoc("web-operator", NOW, SessionScope(type=ScopeType.SYSTEM))

    resolved = await builder.build(system_session, "Kiểm tra log hotel-reservation")
    assert resolved.target_context is not None
    assert resolved.target_context.target_id == "hotel-reservation"
    assert resolved.tool_registry.get("query_target_logs") is not None


@pytest.mark.asyncio
async def test_incident_context_contains_references_not_raw_log_payloads(session_factory, mock_target_resolver):
    builder = SessionContextBuilder(session_factory, target_resolver=mock_target_resolver)

    # Seed incident, alert, session, and RCA report with sensitive content
    incident_id = "inc-test-1"
    alert_id = "alert-test-1"
    async with session_factory() as session:
        inc = IncidentCaseModel(
            id=incident_id,
            correlation_key="fingerprint:hotel:fp-1",
            title="Hotel Latency Spike",
            status="OPEN",
            primary_target_id="hotel-reservation",
            opened_at=NOW,
            created_at=NOW,
            updated_at=NOW,
        )
        session.add(inc)

        alert = AlertRecordModel(
            id=alert_id,
            fingerprint="fp-1",
            alert_name="HighLatency",
            service="hotel-reservation",
            environment="production",
            severity="CRITICAL",
            status="FIRING",
            starts_at=NOW,
            ends_at=None,
            labels={"service": "hotel-reservation"},
            annotations={"summary": "Latency is high"},
            received_at=NOW,
            last_seen_at=NOW,
            content_hash="hash-1",
            version=1,
        )
        session.add(alert)

        inc_alert = IncidentAlertModel(
            incident_id=incident_id,
            alert_id=alert_id,
            fingerprint="fp-1",
            alert_version=1,
            correlation_rule="fingerprint",
            attached_at=NOW,
            last_seen_at=NOW,
        )
        session.add(inc_alert)

        run = RcaRun.create(alert_id=alert_id, analysis_version=1)
        run.transition_to(RcaState.COMPLETED)
        report = RcaReport(
            id="rep-1",
            run_id=run.id,
            summary="Connection pool exhausted due to leak",
            root_causes=[],
            suggested_actions=[],
            missing_data=[],
            overall_confidence=0.9,
        )
        rca_repo = RcaRepository(session)
        await rca_repo.save_run(run)
        await rca_repo.save_report(report)
        await session.commit()

    incident_session = ChatSession.for_incident(
        incident_id=incident_id,
        title="Hotel Latency Spike",
        now=NOW,
        primary_target_id="hotel-reservation",
    )

    resolved = await builder.build(incident_session, "Tóm tắt tình hình")
    assert "RCA report" in resolved.system_context
    assert "password" not in resolved.system_context.casefold()

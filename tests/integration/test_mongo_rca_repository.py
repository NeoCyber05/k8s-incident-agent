"""Integration tests for MongoDB RCA repository, fencing, and live trace."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import uuid
import pytest

from k8s_incident_agent.platform_kernel.mongo_schema import ensure_schema
from k8s_incident_agent.rca.domain import EvidenceReference, RcaReport, RcaRun, RcaState
from k8s_incident_agent.rca.live_trace import LiveTraceWriter, RcaTraceRepository
from k8s_incident_agent.rca.repository import RcaRepository
from k8s_incident_agent.rca.schema import collection_specs
from k8s_incident_agent.rca.trace import TraceEvent, TraceEventKind, TraceEventStatus


@pytest.fixture
async def mongo_rca_repo(mongo_db):
    await ensure_schema(mongo_db, collection_specs())
    return RcaRepository(mongo_db)


@pytest.mark.asyncio
async def test_stale_worker_does_not_overwrite_rca_report(mongo_rca_repo):
    alert_id = f"alert-fenced-{uuid.uuid4().hex[:8]}"
    now = datetime.now(timezone.utc)
    
    # 1. Create run
    run = RcaRun.create(alert_id=alert_id, analysis_version=1)
    await mongo_rca_repo.save_run(run)

    # 2. Worker 1 claims run
    old_claim_token = "worker-1-token"
    run.transition_to(RcaState.COLLECTING_CONTEXT)
    run.claimed_at = now
    run.claim_token = old_claim_token
    run.lease_expires_at = now + timedelta(seconds=30)
    run.attempt = 1
    await mongo_rca_repo.save_run(run)

    # 3. Worker 2 reclaims after timeout or steal
    new_claim_token = "worker-2-token"
    reclaimed = await mongo_rca_repo.get_run_by_id(run.id)
    assert reclaimed is not None
    assert reclaimed.claim_token == old_claim_token

    # Overwrite claim simulating recovery
    reclaimed.claim_token = new_claim_token
    reclaimed.updated_at = now + timedelta(seconds=35)
    await mongo_rca_repo.save_run(reclaimed)

    # 4. Worker 1 finishes late and tries complete_run_fenced with old token
    ok = await mongo_rca_repo.complete_run_fenced(
        run_id=reclaimed.id,
        claim_token=old_claim_token,
        state=RcaState.COMPLETED,
        now=now + timedelta(seconds=40),
    )
    assert ok is False

    # Verify run remains in worker 2's ownership
    stored = await mongo_rca_repo.get_run_by_id(reclaimed.id)
    assert stored is not None
    assert stored.claim_token == new_claim_token
    assert stored.state == RcaState.COLLECTING_CONTEXT


@pytest.mark.asyncio
async def test_concurrent_analysis_version_allocation(mongo_rca_repo):
    alert_id = f"alert-ver-{uuid.uuid4().hex[:8]}"
    
    # Initial version
    v1 = await mongo_rca_repo.get_next_analysis_version(alert_id)
    assert v1 == 1

    run1 = RcaRun.create(alert_id=alert_id, analysis_version=v1)
    await mongo_rca_repo.save_run(run1)

    # Next version
    v2 = await mongo_rca_repo.get_next_analysis_version(alert_id)
    assert v2 == 2

    run2 = RcaRun.create(alert_id=alert_id, analysis_version=v2)
    await mongo_rca_repo.save_run(run2)

    latest = await mongo_rca_repo.get_latest_run_for_alert(alert_id)
    assert latest is not None
    assert latest.analysis_version == 2


@pytest.mark.asyncio
async def test_persist_evidence_and_citations(mongo_rca_repo):
    run_id = f"run-ev-{uuid.uuid4().hex[:8]}"
    alert_id = f"alert-ev-{uuid.uuid4().hex[:8]}"
    
    run = RcaRun.create(alert_id=alert_id, analysis_version=1)
    run.id = run_id
    await mongo_rca_repo.save_run(run)

    evidences = [
        EvidenceReference(
            id=f"ev-metric-{uuid.uuid4().hex[:6]}",
            run_id=run_id,
            type="METRIC",
            query_template_id="http_requests_5xx_rate",
            parameters={"service": "payment-api"},
            time_range={"start": "2026-10-12T00:00:00Z", "end": "2026-10-12T00:10:00Z"},
            checksum="chk-metric-123",
            redacted_excerpt="Elevated 5xx error rate: 15%",
            freshness=datetime.now(timezone.utc) - timedelta(seconds=10),
            parsed=[{"timestamp": "2026-10-12T00:05:00Z", "value": 0.15}],
            metadata={"cluster": "prod-useast1"},
        ),
        EvidenceReference(
            id=f"ev-log-{uuid.uuid4().hex[:6]}",
            run_id=run_id,
            type="LOG",
            query_template_id="payment_errors",
            parameters={"service": "payment-api"},
            time_range={"start": "2026-10-12T00:00:00Z", "end": "2026-10-12T00:10:00Z"},
            checksum="chk-log-456",
            redacted_excerpt="Connection pool timeout to PostgreSQL",
            freshness=datetime.now(timezone.utc) - timedelta(seconds=5),
            parsed=[{"log_level": "ERROR", "message": "Connection pool timeout"}],
            metadata={"source": "loki"},
        ),
    ]

    mapping = await mongo_rca_repo.save_evidences(evidences)
    assert len(mapping) == 2

    # Load back with get_run_by_id
    stored_run = await mongo_rca_repo.get_run_by_id(run_id)
    assert stored_run is not None
    assert len(stored_run.evidences) == 2
    
    ev_types = {e.type for e in stored_run.evidences}
    assert ev_types == {"METRIC", "LOG"}

    metric_ev = next(e for e in stored_run.evidences if e.type == "METRIC")
    assert metric_ev.query_template_id == "http_requests_5xx_rate"
    assert metric_ev.parameters == {"service": "payment-api"}
    assert metric_ev.checksum == "chk-metric-123"
    assert metric_ev.metadata == {"cluster": "prod-useast1"}


@pytest.mark.asyncio
async def test_live_trace_append_sequence_and_replay(mongo_db):
    await ensure_schema(mongo_db, collection_specs())
    run_id = f"run-trace-{uuid.uuid4().hex[:8]}"
    alert_id = f"alert-trace-{uuid.uuid4().hex[:8]}"

    writer = LiveTraceWriter(
        mongo_db,
        run_id=run_id,
        alert_id=alert_id,
    )
    await writer.reset()

    # Enqueue trace events
    events = [
        TraceEvent(
            id="evt-1",
            sequence=1,
            phase="investigation",
            kind=TraceEventKind.PHASE,
            status=TraceEventStatus.RUNNING,
            observation_summary="Starting RCA investigation",
        ),
        TraceEvent(
            id="evt-2",
            sequence=2,
            phase="telemetry",
            kind=TraceEventKind.TOOL_ACTION,
            status=TraceEventStatus.COMPLETED,
            tool="query_prometheus_metric",
            redacted_args={"metric": "error_rate"},
            observation_summary="Fetched error rate spikes",
        ),
        TraceEvent(
            id="evt-3",
            sequence=3,
            phase="synthesis",
            kind=TraceEventKind.EXECUTION_RESULT,
            status=TraceEventStatus.COMPLETED,
            observation_summary="Isolated root cause to database connection pool",
        ),
    ]

    for ev in events:
        writer.enqueue(ev)

    await writer.drain()

    # Replay through RcaTraceRepository
    trace_repo = RcaTraceRepository(mongo_db)
    replayed = await trace_repo.list_for_run(run_id)

    assert len(replayed) == 3
    assert [item["sequence"] for item in replayed] == [1, 2, 3]
    assert replayed[0]["phase"] == "investigation"
    assert replayed[1]["tool"] == "query_prometheus_metric"
    assert replayed[2]["observation_summary"] == "Isolated root cause to database connection pool"


@pytest.mark.asyncio
async def test_claim_due_and_recover_expired_leases(mongo_rca_repo):
    alert_id = f"alert-lease-{uuid.uuid4().hex[:8]}"
    now = datetime.now(timezone.utc)
    
    # 1. Create a queued run
    run = RcaRun.create(alert_id=alert_id, analysis_version=1)
    await mongo_rca_repo.save_run(run)

    # 2. Claim due run
    claimed_runs = await mongo_rca_repo.claim_due(
        worker_id="worker-test-1",
        now=now,
        lease_seconds=10,
        limit=5,
    )
    assert len(claimed_runs) == 1
    claimed = claimed_runs[0]
    assert claimed.id == run.id
    assert claimed.state == RcaState.COLLECTING_CONTEXT
    assert claimed.claimed_by == "worker-test-1"
    assert claimed.claim_token is not None

    # 3. Fast forward time past lease
    expired_time = now + timedelta(seconds=20)
    recovered_count = await mongo_rca_repo.recover_expired_leases(now=expired_time)
    assert recovered_count == 1

    # Verify run is QUEUED again with cleared lease
    stored = await mongo_rca_repo.get_run_by_id(run.id)
    assert stored is not None
    assert stored.state == RcaState.QUEUED
    assert stored.claim_token is None
    assert stored.claimed_by is None
    assert stored.lease_expires_at is None

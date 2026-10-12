"""Task 10: smart-incident recovery-proof closure gate and verifier-freshness regression.

Two independent flows are exercised here (per the design doc, never conflated):

1. ``SmartRecoveryGate`` / ``close_incident_atomic(..., recovery_proof=...)`` --
   the INCIDENT closure gate. The PG-gated test below proves that a new
   firing event landing after the read-only proof was computed, but before
   the closure transaction commits, prevents closure (the proof is
   re-verified inside the lock, never trusted as-is).
2. ``ItsRecoveryVerifier`` -- the remediation ACTION verifier. The plain
   (non-PG) test below proves Prometheus being unreachable still yields an
   inconclusive (neither success nor failure) verdict, confirming Task 10's
   freshness fix did not change this unrelated existing behavior.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from tests.mongo_seed import seed, fetch

from aiops_its.actions.domain import ActionProposalSource, ActionRequest, ActionRisk, TargetRef
from aiops_its.actions.executors.base import ExecutorResult
from aiops_its.alerts.domain import AlertStatus
from aiops_its.alerts.persistence import AlertRecordModel
from aiops_its.chat_sessions.domain import IncidentStatus
from aiops_its.chat_sessions.persistence import IncidentAlertModel, IncidentCaseModel
from aiops_its.chat_sessions.repository import SessionRepository
from aiops_its.detection.smart.persistence import SmartMonitorStateModel
from aiops_its.detection.smart.recovery import SmartRecoveryGate
from aiops_its.its.topology import default_topology_path, load_topology
from aiops_its.its.verification import ItsRecoveryVerifier

SMART_IDENTITY = dict(
    source_id="its-sim",
    segment="simulator",
    environment="production",
    application_id="its",
    monitor_id="cabinet-temp-anomaly",
    entity_id="CB-01",
)


@pytest.mark.asyncio
async def test_new_firing_event_after_proof_prevents_closure(postgres_work_queue_env):
    """A firing event that lands after the read-only proof but before commit must block closure."""
    session_factory = postgres_work_queue_env["session_factory"]
    now = datetime(2026, 10, 7, 12, 0, tzinfo=timezone.utc)
    inc_id = str(uuid4())
    alert_id = str(uuid4())
    fingerprint = f"fp-{uuid4().hex[:8]}"

    async with session_factory() as session:
        await seed(session, 
            IncidentCaseModel(
                id=inc_id,
                correlation_key="corr-race",
                status=IncidentStatus.RECOVERY_PENDING.value,
                title="Sự cố race-condition",
                close_after=now - timedelta(seconds=10),
                opened_at=now - timedelta(minutes=30),
                created_at=now - timedelta(minutes=30),
                updated_at=now - timedelta(minutes=10),
            )
        )
        await seed(session, 
            AlertRecordModel(
                id=alert_id,
                fingerprint=fingerprint,
                alert_name="SmartAnomaly",
                service="its",
                environment="production",
                status=AlertStatus.RESOLVED.value,
                severity="warning",
                labels={"detector": "smart", **SMART_IDENTITY},
                annotations={},
                starts_at=now - timedelta(minutes=30),
                received_at=now - timedelta(minutes=30),
                last_seen_at=now,
                content_hash=f"hash-{uuid4().hex[:8]}",
            )
        )
        await seed(session, 
            IncidentAlertModel(
                incident_id=inc_id,
                alert_id=alert_id,
                fingerprint=fingerprint,
                alert_version=1,
                correlation_rule="fingerprint",
                attached_at=now - timedelta(minutes=30),
                resolved_at=now - timedelta(minutes=15),
                last_seen_at=now,
            )
        )
        await seed(session, 
            SmartMonitorStateModel(
                id=str(uuid4()),
                **SMART_IDENTITY,
                mode="alert",
                phase="normal",
                anomalous_streak=0,
                normal_streak=5,
                last_evaluated_at=now.timestamp(),
                phase_changed_at=now.timestamp(),
                revision=3,
                disposed=False,
                next_snapshot_sequence=1,
            )
        )
        await session.commit()

    # --- 1. read-only proof, computed before any lock is taken ---
    async with session_factory() as session:
        gate = SmartRecoveryGate(session)
        proof = await gate.check(inc_id, now)
    assert proof.eligible is True

    # --- 2. claim the incident for closure (as the maintenance worker would) ---
    async with session_factory() as session:
        repo = SessionRepository(session)
        claimed = await repo.claim_due_incident_closures("worker-race", now, lease_seconds=300, limit=10)
        await session.commit()
    assert len(claimed) == 1
    claim_token = claimed[0].claim_token
    assert claim_token

    # --- 3. a NEW alert fires again for this incident, in between proof and commit ---
    async with session_factory() as session:
        row = await fetch(session, AlertRecordModel, alert_id)
        row.status = AlertStatus.FIRING.value
        await session.commit()

    # --- 4. the closure transaction must refuse to close on the now-stale proof ---
    async with session_factory() as session:
        repo = SessionRepository(session)
        closed = await repo.close_incident_atomic(inc_id, claim_token, now, recovery_proof=proof)
        await session.commit()

    assert closed is False
    async with session_factory() as session:
        rechecked = await fetch(session, IncidentCaseModel, inc_id)
        # Reopened, not left dangling in RECOVERY_PENDING with a dead claim.
        assert rechecked.status == IncidentStatus.OPEN.value


@pytest.mark.asyncio
async def test_stale_state_revision_after_proof_prevents_closure(postgres_work_queue_env):
    """A smart monitor re-evaluation (revision bump) between proof and commit must also block closure."""
    session_factory = postgres_work_queue_env["session_factory"]
    now = datetime(2026, 10, 7, 12, 0, tzinfo=timezone.utc)
    inc_id = str(uuid4())
    alert_id = str(uuid4())
    fingerprint = f"fp-{uuid4().hex[:8]}"

    async with session_factory() as session:
        await seed(session, 
            IncidentCaseModel(
                id=inc_id,
                correlation_key="corr-revision-race",
                status=IncidentStatus.RECOVERY_PENDING.value,
                title="Sự cố revision-race",
                close_after=now - timedelta(seconds=10),
                opened_at=now - timedelta(minutes=30),
                created_at=now - timedelta(minutes=30),
                updated_at=now - timedelta(minutes=10),
            )
        )
        await seed(session, 
            AlertRecordModel(
                id=alert_id,
                fingerprint=fingerprint,
                alert_name="SmartAnomaly",
                service="its",
                environment="production",
                status=AlertStatus.RESOLVED.value,
                severity="warning",
                labels={"detector": "smart", **SMART_IDENTITY},
                annotations={},
                starts_at=now - timedelta(minutes=30),
                received_at=now - timedelta(minutes=30),
                last_seen_at=now,
                content_hash=f"hash-{uuid4().hex[:8]}",
            )
        )
        await seed(session, 
            IncidentAlertModel(
                incident_id=inc_id,
                alert_id=alert_id,
                fingerprint=fingerprint,
                alert_version=1,
                correlation_rule="fingerprint",
                attached_at=now - timedelta(minutes=30),
                resolved_at=now - timedelta(minutes=15),
                last_seen_at=now,
            )
        )
        await seed(session, 
            SmartMonitorStateModel(
                id=str(uuid4()),
                **SMART_IDENTITY,
                mode="alert",
                phase="normal",
                anomalous_streak=0,
                normal_streak=5,
                last_evaluated_at=now.timestamp(),
                phase_changed_at=now.timestamp(),
                revision=3,
                disposed=False,
                next_snapshot_sequence=1,
            )
        )
        await session.commit()

    async with session_factory() as session:
        gate = SmartRecoveryGate(session)
        proof = await gate.check(inc_id, now)
    assert proof.eligible is True

    async with session_factory() as session:
        repo = SessionRepository(session)
        claimed = await repo.claim_due_incident_closures("worker-rev", now, lease_seconds=300, limit=10)
        await session.commit()
    claim_token = claimed[0].claim_token

    # The worker re-evaluates this monitor again (bumps revision) before the closure commits.
    async with session_factory() as session:
        from sqlalchemy import select

        stmt = select(SmartMonitorStateModel).where(
            *(getattr(SmartMonitorStateModel, k) == v for k, v in SMART_IDENTITY.items())
        )
        model = await session.scalar(stmt)
        model.revision = 4
        await session.commit()

    async with session_factory() as session:
        repo = SessionRepository(session)
        closed = await repo.close_incident_atomic(inc_id, claim_token, now, recovery_proof=proof)
        await session.commit()

    assert closed is False
    async with session_factory() as session:
        rechecked = await fetch(session, IncidentCaseModel, inc_id)
        assert rechecked.status == IncidentStatus.RECOVERY_PENDING.value


def _request(device_id: str = "CAM-01") -> ActionRequest:
    target = TargetRef(
        cluster="its-field",
        namespace="nga-tu-so",
        resource_kind="Camera",
        resource_name=device_id,
    )
    return ActionRequest.create(
        action_name="its_reset_poe_port",
        action_version="1",
        arguments={"device_id": device_id},
        target=target,
        target_summary=f"nga-tu-so/{device_id}",
        source=ActionProposalSource.RCA_REPORT,
        source_correlation_ids={},
        reason="test",
        expected_impact="test",
        risk=ActionRisk.MEDIUM,
        blast_radius="test",
        planned_verification="test",
        rollback_guidance="test",
        idempotency_key=f"idemp-{uuid4().hex[:8]}",
    )


@pytest.mark.asyncio
async def test_action_verification_inconclusive_when_prometheus_unreachable():
    """Unrelated to incident closure: plain action-verification stays inconclusive on a Prometheus outage.

    Confirms Task 10's freshness/measurement_id fix inside
    ``ItsRecoveryVerifier`` did not change this pre-existing
    action-approval/verification behavior.
    """

    topology = load_topology(default_topology_path())

    async def always_fails(url, *, site_id=None):
        raise RuntimeError("prometheus unreachable")

    verifier = ItsRecoveryVerifier(
        "http://prom.invalid",
        topology=topology,
        live_query=always_fails,
        timeout_seconds=1.0,
        interval_seconds=0.1,
        required_consecutive=2,
    )
    verdict = await verifier.verify(_request(), ExecutorResult(changed=True, output={}))
    assert verdict.conclusive is False
    assert verdict.succeeded is False

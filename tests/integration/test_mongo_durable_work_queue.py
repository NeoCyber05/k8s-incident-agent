"""MongoDB durable work queue integration tests for RCA and Notification repositories.

Reworked from legacy test_postgres_durable_work_queue.py to verify DurableWorkRepository
protocol conformance, FIFO ordering, lease acquisition, and recovery on MongoDB.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import uuid
import pytest

from k8s_incident_agent.alerts.domain import AlertRecord
from k8s_incident_agent.alerts.repository import AlertRepository
from k8s_incident_agent.notifications.domain import (
    NotificationAttempt,
    NotificationChannel,
    NotificationPhase,
    NotificationState,
)
from k8s_incident_agent.notifications.repository import NotificationRepository
from k8s_incident_agent.platform_kernel.work_wake import DurableWorkRepository
from k8s_incident_agent.rca.domain import RcaRun, RcaState
from k8s_incident_agent.rca.repository import RcaRepository


def _make_test_alert(alert_id: str) -> AlertRecord:
    now = datetime.now(timezone.utc)
    alert = AlertRecord.raise_alert(
        fingerprint=f"fp-{alert_id}",
        alert_name="QueueTestAlert",
        service="test-service",
        environment="test",
        severity="critical",
        starts_at=now,
    )
    alert.id = alert_id
    return alert


def test_durable_work_repository_protocol_conformance_static():
    """Verify statically that Mongo repositories satisfy DurableWorkRepository."""
    assert issubclass(RcaRepository, DurableWorkRepository) or hasattr(RcaRepository, "claim_due")
    assert issubclass(NotificationRepository, DurableWorkRepository) or hasattr(NotificationRepository, "claim_due")


@pytest.mark.mongo
async def test_durable_work_repository_protocol_conformance(mongo_db):
    """Verify runtime instances satisfy DurableWorkRepository protocol."""
    rca_repo = RcaRepository(mongo_db)
    notif_repo = NotificationRepository(mongo_db)

    assert isinstance(rca_repo, DurableWorkRepository)
    assert isinstance(notif_repo, DurableWorkRepository)


@pytest.mark.mongo
async def test_rca_queue_fifo_and_claim_due(mongo_db):
    """Verify RCA runs are claimed in FIFO order by available_at."""
    rca_repo = RcaRepository(mongo_db)
    alert_repo = AlertRepository(mongo_db)

    alert = _make_test_alert("alert-fifo-1")
    await alert_repo.save(alert)

    now = datetime.now(timezone.utc)
    run1 = RcaRun.create(alert_id=alert.id, analysis_version=1)
    run1.available_at = now - timedelta(seconds=10)
    await rca_repo.save_run(run1)

    run2 = RcaRun.create(alert_id=alert.id, analysis_version=2)
    run2.available_at = now - timedelta(seconds=5)
    await rca_repo.save_run(run2)

    claimed = await rca_repo.claim_due("worker-1", now, lease_seconds=30, limit=1)
    assert len(claimed) == 1
    assert claimed[0].id == run1.id
    assert claimed[0].analysis_version == 1


@pytest.mark.mongo
async def test_rca_queue_lease_recovery(mongo_db):
    """Verify expired RCA claims are recovered and made available again."""
    rca_repo = RcaRepository(mongo_db)
    alert_repo = AlertRepository(mongo_db)

    alert = _make_test_alert("alert-rec-1")
    await alert_repo.save(alert)

    past = datetime.now(timezone.utc) - timedelta(seconds=120)
    run = RcaRun.create(alert_id=alert.id, analysis_version=1)
    run.state = RcaState.COLLECTING_CONTEXT
    run.lease_expires_at = past
    run.claimed_by = "dead-worker"
    run.claim_token = "token-1"
    await rca_repo.save_run(run)

    now = datetime.now(timezone.utc)
    recovered = await rca_repo.recover_expired_leases(now)
    assert recovered == 1

    stored = await rca_repo.get_run_by_id(run.id)
    assert stored is not None
    assert stored.state == RcaState.QUEUED
    assert stored.claimed_by is None
    assert stored.claim_token is None


@pytest.mark.mongo
async def test_notification_queue_claim_due_and_renew(mongo_db):
    """Verify notification attempts can be claimed and have leases renewed."""
    notif_repo = NotificationRepository(mongo_db)
    now = datetime.now(timezone.utc)

    attempt = NotificationAttempt.create(
        alert_id="alert-notif-1",
        run_id="run-1",
        channel=NotificationChannel.TELEGRAM,
        phase=NotificationPhase.INITIAL,
    )
    attempt.available_at = now - timedelta(seconds=5)
    await notif_repo.save(attempt)

    claimed = await notif_repo.claim_due("worker-notif", now, lease_seconds=30, limit=1)
    assert len(claimed) == 1
    assert claimed[0].id == attempt.id

    token = claimed[0].claim_token
    assert token is not None

    renewed = await notif_repo.renew_lease(attempt.id, token, now + timedelta(seconds=10), lease_seconds=60)
    assert renewed is True

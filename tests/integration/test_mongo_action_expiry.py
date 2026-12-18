"""Integration tests for MongoDB Action control plane, expiry, approval, and reconciliation."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any
import uuid
import pytest

from k8s_incident_agent.actions.domain import (
    APPROVAL_LIFETIME_SECONDS,
    ActionExecution,
    ActionRequest,
    ActionRisk,
    ActionState,
    TargetRef,
)
from k8s_incident_agent.actions.repository import ActionConflictError, ActionRepository
from k8s_incident_agent.actions.schema import collection_specs
from k8s_incident_agent.actions.service import ActionService
from k8s_incident_agent.platform_kernel.mongo_schema import ensure_schema
from tests.unit.actions.test_domain import make_execution, make_request


@dataclass
class RunnerSpy:
    calls: list[dict[str, Any]] = field(default_factory=list)

    async def execute(self, *args, **kwargs):
        self.calls.append({"args": args, "kwargs": kwargs})
        return {"status": "success"}


@pytest.fixture
async def mongo_action_repo(mongo_db):
    await ensure_schema(mongo_db, collection_specs())
    return ActionRepository(mongo_db)


@pytest.fixture
async def mongo_action_service(mongo_db, mongo_action_repo):
    return ActionService(mongo_db, repository=mongo_action_repo)


@pytest.fixture
def runner_spy():
    return RunnerSpy()


@pytest.fixture
async def expired_action_request(mongo_action_repo):
    # Old timestamp: 1 hour ago
    old_time = datetime.now(timezone.utc) - timedelta(hours=1)
    req = make_request(
        idempotency_key=f"idem-expired-{uuid.uuid4().hex[:8]}",
        state=ActionState.AWAITING_APPROVAL,
        now=old_time,
    )
    # Ensure expires_at is before now
    req.expires_at = old_time + timedelta(seconds=APPROVAL_LIFETIME_SECONDS)
    created = await mongo_action_repo.create(req)
    return created


@pytest.mark.asyncio
async def test_expired_request_cannot_be_approved(
    mongo_action_service, expired_action_request, runner_spy
):
    with pytest.raises(ActionConflictError, match="expired"):
        await mongo_action_service.approve(
            expired_action_request.id,
            fingerprint=expired_action_request.fingerprint,
            actor_id="op-1",
            reason="too late",
        )
    assert runner_spy.calls == []


@pytest.mark.asyncio
async def test_idempotency_different_fingerprint_conflicts(mongo_action_repo):
    key = f"idem-key-{uuid.uuid4().hex[:8]}"
    req1 = make_request(idempotency_key=key, arguments={"replicas": 2})
    await mongo_action_repo.create(req1)

    # Different arguments -> different fingerprint
    req2 = make_request(idempotency_key=key, arguments={"replicas": 5})
    with pytest.raises(ActionConflictError, match="fingerprint"):
        await mongo_action_repo.create(req2)


@pytest.mark.asyncio
async def test_approval_decision_committed_once(mongo_action_service, mongo_action_repo):
    now = datetime.now(timezone.utc)
    req = make_request(
        idempotency_key=f"idem-decision-{uuid.uuid4().hex[:8]}",
        state=ActionState.AWAITING_APPROVAL,
        now=now,
    )
    created = await mongo_action_repo.create(req)

    # 1. First approval succeeds
    approved = await mongo_action_service.approve(
        created.id,
        fingerprint=created.fingerprint,
        actor_id="operator-alice",
        reason="looks good",
    )
    assert approved.state == ActionState.APPROVED
    assert approved.approval is not None
    assert approved.approval.decision == "approved"
    assert approved.approval.operator_id == "operator-alice"

    # 2. Second approval fails
    with pytest.raises(ActionConflictError):
        await mongo_action_service.approve(
            created.id,
            fingerprint=created.fingerprint,
            actor_id="operator-bob",
            reason="approving again",
        )


@pytest.mark.asyncio
async def test_claim_next_and_lease(mongo_action_repo):
    now = datetime.now(timezone.utc)
    req = make_request(
        idempotency_key=f"idem-claim-{uuid.uuid4().hex[:8]}",
        state=ActionState.APPROVED,
        now=now,
    )
    await mongo_action_repo.create(req)

    # 1. First claim succeeds
    claimed = await mongo_action_repo.claim_next(lease_seconds=30)
    assert claimed is not None
    assert claimed.id == req.id
    assert claimed.claimed_at is not None

    # 2. Immediate second claim returns None (leased)
    second_claim = await mongo_action_repo.claim_next(lease_seconds=30)
    assert second_claim is None


@pytest.mark.asyncio
async def test_save_execution_uniqueness(mongo_action_repo):
    now = datetime.now(timezone.utc)
    req = make_request(
        idempotency_key=f"idem-exec-{uuid.uuid4().hex[:8]}",
        state=ActionState.APPROVED,
        now=now,
    )
    await mongo_action_repo.create(req)

    exec1 = make_execution(attempts=1, executor="test-runner")
    await mongo_action_repo.save_execution(req.id, exec1)

    # Attempt 1 again raises conflict
    exec2 = make_execution(attempts=1, executor="test-runner")
    with pytest.raises(ActionConflictError, match="already exists"):
        await mongo_action_repo.save_execution(req.id, exec2)

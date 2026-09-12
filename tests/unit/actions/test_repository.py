from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import MappingProxyType

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from aiops_its.actions.models import ActionAuditModel, ActionRequestModel
from aiops_its.actions.repository import ActionConflictError, ActionRepository
from aiops_its.actions.domain import ActionState
from aiops_its.platform_kernel.database import Base
from tests.unit.actions.test_domain import make_execution, make_request

import aiops_its.actions.models  # noqa: F401  — register tables on Base.metadata

FROZEN_NOW = datetime(2026, 9, 10, 12, 0, tzinfo=timezone.utc)


@pytest.fixture
async def session(monkeypatch):
    monkeypatch.setattr("aiops_its.actions.repository._utcnow", lambda: FROZEN_NOW)
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        yield session
    await engine.dispose()


def _now() -> datetime:
    return FROZEN_NOW


async def _audit_rows(session, request_id: str) -> list[ActionAuditModel]:
    result = await session.scalars(
        select(ActionAuditModel)
        .where(ActionAuditModel.action_request_id == request_id)
        .order_by(ActionAuditModel.sequence)
    )
    return list(result)


@pytest.mark.asyncio
async def test_create_returns_existing_request_for_same_idempotency_key(session):
    repo = ActionRepository(session)
    first = await repo.create(make_request(idempotency_key="chat:run-1:call-1"))
    second = await repo.create(make_request(idempotency_key="chat:run-1:call-1"))
    assert second.id == first.id


@pytest.mark.asyncio
async def test_same_key_with_different_fingerprint_is_conflict(session):
    repo = ActionRepository(session)
    await repo.create(make_request(idempotency_key="same", arguments={"replicas": 2}))
    with pytest.raises(ActionConflictError):
        await repo.create(make_request(idempotency_key="same", arguments={"replicas": 3}))


@pytest.mark.asyncio
async def test_create_proposed_stays_proposed(session):
    repo = ActionRepository(session)
    created = await repo.create(make_request(idempotency_key="proposed-1"))
    loaded = await repo.get(created.id)
    assert created.state is ActionState.PROPOSED
    assert loaded is not None
    assert loaded.state is ActionState.PROPOSED


@pytest.mark.asyncio
async def test_approval_requires_current_fingerprint_and_is_single_use(session):
    repo = ActionRepository(session)
    request = await repo.create(make_request(state=ActionState.AWAITING_APPROVAL))
    with pytest.raises(ActionConflictError, match="fingerprint"):
        await repo.decide(request.id, decision="approved", fingerprint="stale", actor_id="op-1", reason="incident mitigation")
    approved = await repo.decide(request.id, decision="approved", fingerprint=request.fingerprint, actor_id="op-1", reason="incident mitigation")
    with pytest.raises(ActionConflictError):
        await repo.decide(request.id, decision="approved", fingerprint=request.fingerprint, actor_id="op-2", reason="duplicate")
    assert approved.state is ActionState.APPROVED


@pytest.mark.asyncio
async def test_reject_decision(session):
    repo = ActionRepository(session)
    request = await repo.create(
        make_request(
            state=ActionState.AWAITING_APPROVAL,
            now=_now(),
            idempotency_key="reject-1",
        )
    )
    rejected = await repo.decide(
        request.id,
        decision="rejected",
        fingerprint=request.fingerprint,
        actor_id="op-1",
        reason="too risky",
    )
    loaded = await repo.get(request.id)
    assert rejected.state is ActionState.REJECTED
    assert loaded is not None
    assert loaded.state is ActionState.REJECTED
    assert loaded.approval is not None
    assert loaded.approval.decision == "rejected"
    assert loaded.approval.rejection_reason == "too risky"


@pytest.mark.asyncio
async def test_cancel_from_awaiting(session):
    repo = ActionRepository(session)
    request = await repo.create(
        make_request(state=ActionState.AWAITING_APPROVAL, idempotency_key="cancel-1")
    )
    cancelled = await repo.cancel(request.id, actor_id="op-1", reason="abort")
    loaded = await repo.get(request.id)
    assert cancelled.state is ActionState.CANCELLED
    assert loaded is not None
    assert loaded.state is ActionState.CANCELLED


@pytest.mark.asyncio
async def test_expired_cannot_approve(session):
    repo = ActionRepository(session)
    request = await repo.create(
        make_request(
            state=ActionState.AWAITING_APPROVAL,
            now=_now() - timedelta(seconds=700),
            idempotency_key="expired-approve",
        )
    )
    with pytest.raises(ActionConflictError):
        await repo.decide(
            request.id,
            decision="approved",
            fingerprint=request.fingerprint,
            actor_id="op-1",
            reason="too late",
        )


@pytest.mark.asyncio
async def test_claim_next_none_when_nothing_approved(session):
    repo = ActionRepository(session)
    await repo.create(make_request(state=ActionState.PROPOSED, now=_now(), idempotency_key="none-1"))
    assert await repo.claim_next() is None


@pytest.mark.asyncio
async def test_claim_next_leases_approved_unexpired_second_claim_none(session):
    repo = ActionRepository(session)
    request = await repo.create(
        make_request(
            state=ActionState.APPROVED,
            now=_now(),
            idempotency_key="claim-1",
        )
    )
    claimed = await repo.claim_next()
    assert claimed is not None
    assert claimed.id == request.id
    assert claimed.state is ActionState.APPROVED
    assert claimed.claimed_at is not None
    assert await repo.claim_next() is None


@pytest.mark.asyncio
async def test_claim_next_reclaims_stale_claimed_at(session):
    repo = ActionRepository(session)
    request = await repo.create(
        make_request(state=ActionState.APPROVED, now=_now(), idempotency_key="stale-1")
    )
    first = await repo.claim_next(lease_seconds=60)
    assert first is not None
    model = await session.get(ActionRequestModel, request.id)
    assert model is not None
    model.claimed_at = _now() - timedelta(seconds=120)
    await session.commit()
    reclaimed = await repo.claim_next(lease_seconds=60)
    assert reclaimed is not None
    assert reclaimed.id == request.id


@pytest.mark.asyncio
async def test_claim_next_skips_expired_and_non_approved(session):
    repo = ActionRepository(session)
    now = _now()
    await repo.create(make_request(state=ActionState.PROPOSED, now=now, idempotency_key="skip-proposed"))
    await repo.create(
        make_request(state=ActionState.AWAITING_APPROVAL, now=now, idempotency_key="skip-awaiting")
    )
    await repo.create(
        make_request(
            state=ActionState.APPROVED,
            now=now - timedelta(hours=1),
            idempotency_key="skip-expired",
        )
    )
    assert await repo.claim_next() is None


@pytest.mark.asyncio
async def test_save_execution_roundtrip(session):
    repo = ActionRepository(session)
    request = await repo.create(make_request(idempotency_key="exec-1"))
    execution = make_execution(
        attempts=1,
        redacted_output={"status": "ok", "nested": {"a": 1}},
        verification_evidence_refs=("ev-1",),
    )
    await repo.save_execution(request.id, execution)
    loaded = await repo.get(request.id)
    assert loaded is not None
    assert loaded.execution is not None
    assert loaded.execution.attempts == 1
    assert loaded.execution.redacted_output["status"] == "ok"
    assert loaded.execution.redacted_output["nested"]["a"] == 1
    assert loaded.execution.verification_evidence_refs == ("ev-1",)
    with pytest.raises(ActionConflictError):
        await repo.save_execution(request.id, execution)


@pytest.mark.asyncio
async def test_get_and_list(session):
    repo = ActionRepository(session)
    older = await repo.create(
        make_request(
            idempotency_key="list-old",
            now=datetime(2026, 9, 10, 11, 0, tzinfo=timezone.utc),
        )
    )
    newer = await repo.create(
        make_request(
            state=ActionState.AWAITING_APPROVAL,
            idempotency_key="list-new",
            now=datetime(2026, 9, 10, 12, 0, tzinfo=timezone.utc),
        )
    )
    assert await repo.get("missing") is None
    got = await repo.get(older.id)
    assert got is not None
    assert got.id == older.id
    ordered = await repo.list()
    assert [item.id for item in ordered] == [newer.id, older.id]
    only_awaiting = await repo.list(state=ActionState.AWAITING_APPROVAL)
    assert [item.id for item in only_awaiting] == [newer.id]
    assert len(await repo.list(limit=1)) == 1


@pytest.mark.asyncio
async def test_lock_version_increments_on_decide(session):
    repo = ActionRepository(session)
    request = await repo.create(
        make_request(
            state=ActionState.AWAITING_APPROVAL,
            now=_now(),
            idempotency_key="lock-1",
        )
    )
    before = request.lock_version
    approved = await repo.decide(
        request.id,
        decision="approved",
        fingerprint=request.fingerprint,
        actor_id="op-1",
        reason="go",
    )
    loaded = await repo.get(request.id)
    assert approved.lock_version == before + 1
    assert loaded is not None
    assert loaded.lock_version == before + 1


@pytest.mark.asyncio
async def test_audit_event_appended_on_create_and_decide(session):
    repo = ActionRepository(session)
    request = await repo.create(
        make_request(
            state=ActionState.AWAITING_APPROVAL,
            now=_now(),
            idempotency_key="audit-1",
        )
    )
    created_rows = await _audit_rows(session, request.id)
    assert [row.sequence for row in created_rows] == [1]
    await repo.decide(
        request.id,
        decision="approved",
        fingerprint=request.fingerprint,
        actor_id="op-1",
        reason="incident mitigation",
    )
    rows = await _audit_rows(session, request.id)
    assert [row.sequence for row in rows] == [1, 2]
    assert rows[0].event_type == "created"
    assert rows[1].event_type == "approved"


@pytest.mark.asyncio
async def test_mapping_proxy_arguments_persist_and_reload(session):
    repo = ActionRepository(session)
    arguments = MappingProxyType(
        {"replicas": 3, "labels": MappingProxyType({"tier": "prod"})}
    )
    preconditions = MappingProxyType(
        {"resource_version": "9", "nested": MappingProxyType({"x": 1})}
    )
    created = await repo.create(
        make_request(
            arguments=arguments,
            preconditions=preconditions,
            idempotency_key="proxy-1",
        )
    )
    loaded = await repo.get(created.id)
    assert loaded is not None
    assert loaded.arguments["replicas"] == 3
    assert loaded.arguments["labels"]["tier"] == "prod"
    assert loaded.preconditions["nested"]["x"] == 1

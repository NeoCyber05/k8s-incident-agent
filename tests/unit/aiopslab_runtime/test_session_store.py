"""Unit tests for Kubernetes Lease and Mutation Receipt Store."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import pytest

from k8s_incident_agent.aiopslab_runtime.session_models import SessionPhase, SessionReceipt
from k8s_incident_agent.aiopslab_runtime.session_store import (
    ReceiptConflictError,
    SessionLeaseConflict,
    SessionNotFoundError,
    SessionReceiptStore,
)


@pytest.fixture
def store() -> SessionReceiptStore:
    return SessionReceiptStore(in_memory=True)


@pytest.mark.asyncio
async def test_second_owner_cannot_acquire_live_namespace_lease(store: SessionReceiptStore) -> None:
    await store.acquire("hotel-reservation", "test-hotel-reservation", "run-1", ttl_seconds=60)
    with pytest.raises(SessionLeaseConflict, match="run-1"):
        await store.acquire("hotel-reservation", "test-hotel-reservation", "run-2", ttl_seconds=60)


@pytest.mark.asyncio
async def test_second_owner_can_acquire_after_first_owner_expires(store: SessionReceiptStore) -> None:
    # Seed an expired lease for run-1
    expired_at = datetime.now(timezone.utc) - timedelta(seconds=10)
    store.seed(
        SessionReceipt(
            lab_run_id="run-1",
            application_id="hotel-reservation",
            namespace="test-hotel-reservation",
            phase=SessionPhase.OBSERVING.value,
            workload_name=None,
            mutation_attempted=False,
            mutation_confirmed=False,
            recovery_status="NOT_REQUIRED",
            lease_expires_at=expired_at,
            updated_at=expired_at,
        )
    )

    # run-2 should now be able to acquire
    receipt2 = await store.acquire("hotel-reservation", "test-hotel-reservation", "run-2", ttl_seconds=60)
    assert receipt2.lab_run_id == "run-2"


@pytest.mark.asyncio
async def test_receipt_contains_no_secret_values(store: SessionReceiptStore) -> None:
    await store.acquire("hotel-reservation", "test-hotel-reservation", "run-1", ttl_seconds=60)
    receipt = await store.record_phase("run-1", "INJECTING_FAULT", mutation_attempted=True, mutation_confirmed=False)
    payload = json.dumps(receipt.to_public_dict()).casefold()
    assert "token" not in payload
    assert "kubeconfig" not in payload
    assert "password" not in payload


@pytest.mark.asyncio
async def test_renew_lease_updates_expiration(store: SessionReceiptStore) -> None:
    receipt = await store.acquire("hotel-reservation", "test-hotel-reservation", "run-1", ttl_seconds=10)
    old_exp = receipt.lease_expires_at

    renewed = await store.renew("run-1", ttl_seconds=120)
    assert renewed.lease_expires_at > old_exp


@pytest.mark.asyncio
async def test_record_phase_with_cas_conflict(store: SessionReceiptStore) -> None:
    receipt = await store.acquire("hotel-reservation", "test-hotel-reservation", "run-1", ttl_seconds=60)
    current_version = receipt.resource_version

    # Success with valid expected_resource_version
    updated = await store.record_phase(
        "run-1",
        SessionPhase.INJECTING_FAULT.value,
        mutation_attempted=True,
        expected_resource_version=current_version,
    )
    assert updated.phase == SessionPhase.INJECTING_FAULT.value

    # Failure with stale expected_resource_version
    with pytest.raises(ReceiptConflictError, match="Receipt conflict"):
        await store.record_phase(
            "run-1",
            SessionPhase.OBSERVING.value,
            expected_resource_version="stale-version-999",
        )


@pytest.mark.asyncio
async def test_release_allows_immediate_reacquisition(store: SessionReceiptStore) -> None:
    await store.acquire("hotel-reservation", "test-hotel-reservation", "run-1", ttl_seconds=60)
    await store.release("run-1")

    # run-2 can now acquire immediately
    receipt2 = await store.acquire("hotel-reservation", "test-hotel-reservation", "run-2", ttl_seconds=60)
    assert receipt2.lab_run_id == "run-2"


@pytest.mark.asyncio
async def test_list_orphans_ignores_active_and_completed_and_sorts_by_updated_at(
    store: SessionReceiptStore,
) -> None:
    now = datetime.now(timezone.utc)
    expired_time = now - timedelta(seconds=100)

    # 1. Active lease, non-terminal -> NOT an orphan
    store.seed(
        SessionReceipt(
            lab_run_id="run-active",
            application_id="hotel-reservation",
            namespace="test-hotel-reservation-1",
            phase=SessionPhase.OBSERVING.value,
            workload_name=None,
            mutation_attempted=True,
            mutation_confirmed=True,
            recovery_status="PENDING",
            lease_expires_at=now + timedelta(seconds=60),
            updated_at=now,
        )
    )

    # 2. Expired lease, completed -> NOT an orphan
    store.seed(
        SessionReceipt(
            lab_run_id="run-completed",
            application_id="hotel-reservation",
            namespace="test-hotel-reservation-2",
            phase=SessionPhase.COMPLETED.value,
            workload_name=None,
            mutation_attempted=True,
            mutation_confirmed=True,
            recovery_status="SUCCEEDED",
            lease_expires_at=expired_time,
            updated_at=now - timedelta(seconds=50),
        )
    )

    # 3. Expired lease, non-terminal, updated later -> IS an orphan (second in order)
    store.seed(
        SessionReceipt(
            lab_run_id="run-orphan-2",
            application_id="hotel-reservation",
            namespace="test-hotel-reservation-3",
            phase=SessionPhase.INJECTING_FAULT.value,
            workload_name=None,
            mutation_attempted=True,
            mutation_confirmed=False,
            recovery_status="PENDING",
            lease_expires_at=expired_time,
            updated_at=now - timedelta(seconds=30),
        )
    )

    # 4. Expired lease, non-terminal, updated earlier -> IS an orphan (first in order)
    store.seed(
        SessionReceipt(
            lab_run_id="run-orphan-1",
            application_id="hotel-reservation",
            namespace="test-hotel-reservation-4",
            phase=SessionPhase.OBSERVING.value,
            workload_name=None,
            mutation_attempted=True,
            mutation_confirmed=True,
            recovery_status="PENDING",
            lease_expires_at=expired_time,
            updated_at=now - timedelta(seconds=80),
        )
    )

    orphans = await store.list_orphans(now)
    assert len(orphans) == 2
    assert [o.lab_run_id for o in orphans] == ["run-orphan-1", "run-orphan-2"]

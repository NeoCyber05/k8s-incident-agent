from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import pytest

from k8s_incident_agent.platform_kernel.mongo_queue import (
    QueueClaim,
    claim_one,
    fenced_update,
    renew_claim,
)


@pytest.mark.mongo
async def test_only_one_worker_claims_one_due_job(mongo_db):
    now = datetime.now(timezone.utc)
    await mongo_db.queue_probe.insert_one({
        "_id": "job_1",
        "state": "queued",
        "available_at": now,
        "attempts": 0,
    })

    claims = await asyncio.gather(*(
        claim_one(
            mongo_db.queue_probe,
            eligible_filter={"state": "queued", "available_at": {"$lte": now}},
            sort=[("available_at", 1), ("_id", 1)],
            worker_id=f"w{i}",
            now=now,
            lease_seconds=30,
            claimed_state="running",
        )
        for i in range(16)
    ))

    successful = [c for c in claims if c is not None]
    assert len(successful) == 1
    winner = successful[0]
    assert winner.work_id == "job_1"
    assert winner.lease_expires_at > now

    doc = await mongo_db.queue_probe.find_one({"_id": "job_1"})
    assert doc["state"] == "running"
    assert doc["attempts"] == 1
    assert doc["claimed_by"] == winner.worker_id


@pytest.mark.mongo
async def test_renew_and_fenced_update_reject_expired_lease(mongo_db):
    now = datetime.now(timezone.utc)
    await mongo_db.queue_probe.insert_one({
        "_id": "job_2",
        "state": "queued",
        "available_at": now,
        "attempts": 0,
    })

    claim = await claim_one(
        mongo_db.queue_probe,
        eligible_filter={"state": "queued", "available_at": {"$lte": now}},
        sort=[("available_at", 1), ("_id", 1)],
        worker_id="w1",
        now=now,
        lease_seconds=10,
        claimed_state="running",
    )
    assert claim is not None

    # While lease is valid, renew succeeds
    renew_ok = await renew_claim(mongo_db.queue_probe, claim, now=now + timedelta(seconds=5), lease_seconds=10)
    assert renew_ok is True

    # When lease has expired (now > lease_expires_at), renew fails
    past_lease = now + timedelta(seconds=20)
    renew_failed = await renew_claim(mongo_db.queue_probe, claim, now=past_lease, lease_seconds=10)
    assert renew_failed is False

    # Fenced update with expired lease also fails
    fenced_ok = await fenced_update(
        mongo_db.queue_probe,
        claim,
        now=past_lease,
        allowed_states=("running",),
        update={"$set": {"state": "completed"}},
    )
    assert fenced_ok is False

    # Document remains in running state because stale update was fenced off
    doc = await mongo_db.queue_probe.find_one({"_id": "job_2"})
    assert doc["state"] == "running"


def test_queue_claim_dataclass_contract():
    now = datetime.now(timezone.utc)
    claim = QueueClaim(
        work_id="job_x",
        claim_token="tok_123",
        worker_id="worker_a",
        lease_expires_at=now,
        document={"_id": "job_x"},
    )
    assert claim.work_id == "job_x"
    assert claim.claim_token == "tok_123"
    assert claim.worker_id == "worker_a"

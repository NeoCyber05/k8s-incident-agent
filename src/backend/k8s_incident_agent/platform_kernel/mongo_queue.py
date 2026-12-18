"""MongoDB queue primitives: atomic claim, renew, and stale-worker fenced updates."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
import uuid

from pymongo import ReturnDocument
from pymongo.asynchronous.client_session import AsyncClientSession
from pymongo.asynchronous.collection import AsyncCollection


@dataclass(frozen=True)
class QueueClaim:
    """Represents an active, fenced lease on a queue document."""

    work_id: str | int
    claim_token: str
    worker_id: str
    lease_expires_at: datetime
    document: dict[str, Any]


async def claim_one(
    collection: AsyncCollection,
    *,
    eligible_filter: dict[str, Any],
    sort: list[tuple[str, int]],
    worker_id: str,
    now: datetime,
    lease_seconds: int,
    claimed_state: str,
    session: AsyncClientSession | None = None,
) -> QueueClaim | None:
    """Atomically find and claim one eligible queue work item.

    Uses `find_one_and_update` with ReturnDocument.AFTER to ensure exactly
    one worker claims the item and increments attempt count.
    """
    claim_token = str(uuid.uuid4())
    lease_expires_at = now + timedelta(seconds=lease_seconds)

    update: dict[str, Any] = {
        "$set": {
            "state": claimed_state,
            "claim_token": claim_token,
            "claimed_by": worker_id,
            "claimed_at": now,
            "lease_expires_at": lease_expires_at,
        },
        "$inc": {
            "attempts": 1,
        },
    }

    kwargs: dict[str, Any] = {}
    if session is not None:
        kwargs["session"] = session

    doc = await collection.find_one_and_update(
        eligible_filter,
        update,
        sort=sort,
        return_document=ReturnDocument.AFTER,
        **kwargs,
    )
    if doc is None:
        return None

    return QueueClaim(
        work_id=doc["_id"],
        claim_token=claim_token,
        worker_id=worker_id,
        lease_expires_at=lease_expires_at,
        document=doc,
    )


async def renew_claim(
    collection: AsyncCollection,
    claim: QueueClaim,
    *,
    now: datetime,
    lease_seconds: int,
    session: AsyncClientSession | None = None,
) -> bool:
    """Renew an active lease before it expires.

    Fenced by claim_token, worker_id, and `lease_expires_at > now`.
    Returns False if the lease has already expired or was claimed by another worker.
    """
    new_expires_at = now + timedelta(seconds=lease_seconds)
    filter_q: dict[str, Any] = {
        "_id": claim.work_id,
        "claim_token": claim.claim_token,
        "claimed_by": claim.worker_id,
        "lease_expires_at": {"$gt": now},
    }
    update = {
        "$set": {
            "lease_expires_at": new_expires_at,
        }
    }
    kwargs: dict[str, Any] = {}
    if session is not None:
        kwargs["session"] = session

    res = await collection.update_one(filter_q, update, **kwargs)
    return res.modified_count > 0


async def fenced_update(
    collection: AsyncCollection,
    claim: QueueClaim,
    *,
    now: datetime,
    allowed_states: tuple[str, ...],
    update: dict[str, Any],
    session: AsyncClientSession | None = None,
) -> bool:
    """Perform a fenced terminal or status update on the claimed document.

    Ensures the worker still holds a valid lease (`lease_expires_at > now`)
    and the document is in one of the allowed_states.
    """
    filter_q: dict[str, Any] = {
        "_id": claim.work_id,
        "claim_token": claim.claim_token,
        "claimed_by": claim.worker_id,
        "state": {"$in": list(allowed_states)},
        "lease_expires_at": {"$gt": now},
    }
    kwargs: dict[str, Any] = {}
    if session is not None:
        kwargs["session"] = session

    res = await collection.update_one(filter_q, update, **kwargs)
    return res.modified_count > 0

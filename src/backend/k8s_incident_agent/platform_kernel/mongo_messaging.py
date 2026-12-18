"""MongoDB implementations of transactional Outbox and Inbox repositories."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from pymongo.asynchronous.client_session import AsyncClientSession
from pymongo.asynchronous.collection import AsyncCollection
from pymongo.asynchronous.database import AsyncDatabase

from k8s_incident_agent.platform_kernel.mongo_queue import QueueClaim, claim_one, fenced_update


class MongoOutboxRepository:
    """Manages transactional outbox events stored in MongoDB."""

    def __init__(self, db: AsyncDatabase) -> None:
        self.db = db
        self.collection: AsyncCollection = db.outbox_events

    async def append(
        self,
        event_id: str,
        topic: str,
        partition_key: str,
        payload: dict[str, Any] | str,
        *,
        session: AsyncClientSession,
    ) -> None:
        """Append an outbox event within the caller's multi-document transaction."""
        now = datetime.now(timezone.utc)
        doc = {
            "_id": event_id,
            "topic": topic,
            "partition_key": partition_key,
            "payload": payload,
            "created_at": now,
            "published_at": None,
            "status": "pending",
            "attempts": 0,
            "last_error": None,
            "claim_token": None,
            "claimed_by": None,
            "lease_expires_at": None,
            "purge_at": None,
        }
        await self.collection.insert_one(doc, session=session)

    async def claim(
        self,
        event_id: str,
        *,
        worker_id: str,
        now: datetime,
        lease_seconds: int = 30,
        session: AsyncClientSession | None = None,
    ) -> QueueClaim | None:
        """Claim a specific outbox event for publishing."""
        filter_q = {
            "_id": event_id,
            "status": {"$in": ["pending", "claimed"]},
            "$or": [
                {"lease_expires_at": None},
                {"lease_expires_at": {"$lte": now}},
            ],
        }
        return await claim_one(
            self.collection,
            eligible_filter=filter_q,
            sort=[("_id", 1)],
            worker_id=worker_id,
            now=now,
            lease_seconds=lease_seconds,
            claimed_state="claimed",
            session=session,
        )

    async def claim_batch(
        self,
        *,
        worker_id: str,
        now: datetime,
        batch_size: int = 50,
        lease_seconds: int = 30,
    ) -> list[QueueClaim]:
        """Claim up to batch_size pending domain outbox events (excluding live events)."""
        filter_q = {
            "topic": {"$not": {"$regex": r"^live\."}},
            "status": {"$in": ["pending", "claimed"]},
            "$or": [
                {"lease_expires_at": None},
                {"lease_expires_at": {"$lte": now}},
            ],
        }
        claims: list[QueueClaim] = []
        for _ in range(batch_size):
            c = await claim_one(
                self.collection,
                eligible_filter=filter_q,
                sort=[("created_at", 1), ("_id", 1)],
                worker_id=worker_id,
                now=now,
                lease_seconds=lease_seconds,
                claimed_state="claimed",
            )
            if c is None:
                break
            claims.append(c)
        return claims

    async def mark_published(
        self,
        claim: QueueClaim,
        *,
        now: datetime,
        retention_days: int = 7,
        session: AsyncClientSession | None = None,
    ) -> bool:
        """Mark event published and set purge_at TTL date, fenced by active lease."""
        purge_at = now + timedelta(days=retention_days)
        update = {
            "$set": {
                "status": "published",
                "published_at": now,
                "purge_at": purge_at,
            }
        }
        return await fenced_update(
            self.collection,
            claim,
            now=now,
            allowed_states=("claimed",),
            update=update,
            session=session,
        )

    async def record_failure(
        self,
        claim: QueueClaim,
        *,
        now: datetime,
        error_message: str,
        session: AsyncClientSession | None = None,
    ) -> bool:
        """Record a publishing failure and reset status to pending for retry."""
        update = {
            "$set": {
                "status": "pending",
                "last_error": error_message,
                "lease_expires_at": None,
            }
        }
        return await fenced_update(
            self.collection,
            claim,
            now=now,
            allowed_states=("claimed",),
            update=update,
            session=session,
        )


class MongoInboxRepository:
    """Manages idempotent message processing records in MongoDB."""

    def __init__(self, db: AsyncDatabase) -> None:
        self.db = db
        self.collection: AsyncCollection = db.inbox_events

    async def claim(
        self,
        consumer: str,
        event_id: str,
        *,
        session: AsyncClientSession | None = None,
    ) -> None:
        """Insert inbox marker.

        Raises DuplicateKeyError if already processed, causing the transaction
        to abort cleanly.
        """
        now = datetime.now(timezone.utc)
        doc = {
            "_id": f"{consumer}:{event_id}",
            "consumer": consumer,
            "event_id": event_id,
            "processed_at": now,
        }
        await self.collection.insert_one(doc, session=session)

    async def is_processed(self, consumer: str, event_id: str) -> bool:
        """Check if an event was already successfully processed and committed."""
        doc = await self.collection.find_one({"_id": f"{consumer}:{event_id}"})
        return doc is not None

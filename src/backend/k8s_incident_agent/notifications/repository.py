"""Transactional repository for notification attempts and progressive threads on MongoDB."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Optional, Union
import uuid

from pymongo import ReturnDocument
from pymongo.asynchronous.client_session import AsyncClientSession
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import DuplicateKeyError

from k8s_incident_agent.notifications.documents import (
    document_to_notification_attempt,
    document_to_notification_thread,
    ensure_utc,
    notification_attempt_to_document,
    notification_thread_to_document,
)
from k8s_incident_agent.notifications.domain import (
    NotificationAttempt,
    NotificationChannel,
    NotificationPhase,
    NotificationState,
    NotificationThread,
)
from k8s_incident_agent.notifications.schema import (
    NOTIFICATION_ATTEMPTS_COLLECTION,
    NOTIFICATION_THREADS_COLLECTION,
)

DEFAULT_CLAIM_LEASE_SECONDS = 300


class NotificationRepository:
    def __init__(self, session_or_db: Any):
        self.db: Any = session_or_db
        self.session: Any = None
        self._attempts_col = self.db[NOTIFICATION_ATTEMPTS_COLLECTION]
        self._threads_col = self.db[NOTIFICATION_THREADS_COLLECTION]

    async def get_by_id(self, attempt_id: str) -> Optional[NotificationAttempt]:
        doc = await self._attempts_col.find_one({"_id": attempt_id})
        return document_to_notification_attempt(doc) if doc else None

    async def get_by_dedup_key(self, dedup_key: str) -> Optional[NotificationAttempt]:
        doc = await self._attempts_col.find_one({"dedup_key": dedup_key})
        if doc is None:
            parts = dedup_key.split(":")
            if len(parts) == 4:
                channel, alert_id, run_id, version = parts
                equiv_key = f"{channel}:{alert_id}:{run_id}:INITIAL:1:{version}"
                doc = await self._attempts_col.find_one({"dedup_key": equiv_key})
            elif len(parts) == 6:
                channel, alert_id, run_id, _phase, _rev, version = parts
                equiv_key = f"{channel}:{alert_id}:{run_id}:{version}"
                doc = await self._attempts_col.find_one({"dedup_key": equiv_key})
        return document_to_notification_attempt(doc) if doc else None

    async def get_by_alert_id(self, alert_id: str) -> Optional[NotificationAttempt]:
        doc = await self._attempts_col.find_one(
            {"alert_id": alert_id}, sort=[("created_at", -1)]
        )
        return document_to_notification_attempt(doc) if doc else None

    async def list_by_alert_id(self, alert_id: str) -> list[NotificationAttempt]:
        cursor = self._attempts_col.find({"alert_id": alert_id}).sort(
            [("created_at", -1), ("_id", -1)]
        )
        return [document_to_notification_attempt(doc) async for doc in cursor]

    async def claim_due(
        self,
        worker_id: str,
        now: datetime,
        lease_seconds: int,
        limit: int,
        session: AsyncClientSession | None = None,
    ) -> list[NotificationAttempt]:
        now_utc = ensure_utc(now) or datetime.now(timezone.utc)
        filter_q = {
            "state": {
                "$in": [
                    NotificationState.PENDING.value,
                    NotificationState.RETRYING.value,
                ]
            },
            "available_at": {"$lte": now_utc},
        }
        claimed_items: list[NotificationAttempt] = []
        for _ in range(limit):
            token = uuid.uuid4().hex
            lease_expires = now_utc + timedelta(seconds=lease_seconds)
            doc = await self._attempts_col.find_one_and_update(
                filter_q,
                {
                    "$set": {
                        "state": NotificationState.SENDING.value,
                        "claim_token": token,
                        "claimed_by": worker_id,
                        "claimed_at": now_utc,
                        "lease_expires_at": lease_expires,
                        "updated_at": now_utc,
                    },
                    "$inc": {"attempt": 1},
                },
                sort=[("available_at", 1), ("created_at", 1), ("_id", 1)],
                return_document=ReturnDocument.AFTER,
                session=session,
            )
            if doc is None:
                break
            claimed_items.append(document_to_notification_attempt(doc))
        return claimed_items

    async def next_due_at(self) -> Optional[datetime]:
        doc = await self._attempts_col.find_one(
            {
                "state": {
                    "$in": [
                        NotificationState.PENDING.value,
                        NotificationState.RETRYING.value,
                    ]
                }
            },
            sort=[("available_at", 1)],
            projection={"available_at": 1},
        )
        return ensure_utc(doc["available_at"]) if doc else None

    async def renew_lease(
        self,
        work_id: str,
        claim_token: str,
        now: datetime,
        lease_seconds: int,
        session: AsyncClientSession | None = None,
    ) -> bool:
        now_utc = ensure_utc(now) or datetime.now(timezone.utc)
        res = await self._attempts_col.update_one(
            {
                "_id": work_id,
                "claim_token": claim_token,
                "state": NotificationState.SENDING.value,
            },
            {
                "$set": {
                    "lease_expires_at": now_utc + timedelta(seconds=lease_seconds),
                    "updated_at": now_utc,
                }
            },
            session=session,
        )
        return res.modified_count == 1

    async def recover_expired_leases(
        self, now: datetime, session: AsyncClientSession | None = None
    ) -> int:
        now_utc = ensure_utc(now) or datetime.now(timezone.utc)
        res = await self._attempts_col.update_many(
            {
                "state": NotificationState.SENDING.value,
                "lease_expires_at": {"$ne": None, "$lte": now_utc},
            },
            {
                "$set": {
                    "state": NotificationState.PENDING.value,
                    "claim_token": None,
                    "claimed_by": None,
                    "claimed_at": None,
                    "lease_expires_at": None,
                    "updated_at": now_utc,
                }
            },
            session=session,
        )
        return res.modified_count

    async def complete_attempt_fenced(
        self,
        attempt_id: str,
        claim_token: str,
        state: NotificationState,
        now: datetime,
        provider_message_id: Optional[str] = None,
        last_error: Optional[str] = None,
        available_at: Optional[datetime] = None,
        session: AsyncClientSession | None = None,
    ) -> bool:
        now_utc = ensure_utc(now) or datetime.now(timezone.utc)
        values: dict[str, Any] = {
            "state": state.value if isinstance(state, NotificationState) else str(state),
            "claim_token": None,
            "claimed_by": None,
            "claimed_at": None,
            "lease_expires_at": None,
            "updated_at": now_utc,
        }
        if provider_message_id is not None:
            values["provider_message_id"] = provider_message_id
        if last_error is not None:
            values["last_error"] = last_error
        if available_at is not None:
            values["available_at"] = ensure_utc(available_at)
        elif state == NotificationState.RETRYING:
            values["available_at"] = now_utc

        res = await self._attempts_col.update_one(
            {
                "_id": attempt_id,
                "state": NotificationState.SENDING.value,
                "claim_token": claim_token,
            },
            {"$set": values},
            session=session,
        )
        return res.modified_count == 1

    async def claim_next_pending(
        self, now: Optional[datetime] = None
    ) -> Optional[NotificationAttempt]:
        claimed = await self.claim_due(
            worker_id="default-worker",
            now=now or datetime.now(timezone.utc),
            lease_seconds=DEFAULT_CLAIM_LEASE_SECONDS,
            limit=1,
        )
        return claimed[0] if claimed else None

    async def claim_oldest_pending(self) -> Optional[NotificationAttempt]:
        return await self.claim_next_pending()

    async def claim_next_pending_or_retrying(self) -> Optional[NotificationAttempt]:
        return await self.claim_next_pending()

    async def recover_stale_claims(
        self,
        lease_seconds: int = DEFAULT_CLAIM_LEASE_SECONDS,
    ) -> int:
        cutoff = datetime.now(timezone.utc) - timedelta(seconds=lease_seconds)
        return await self.recover_expired_leases(cutoff)

    async def claim_by_id(
        self,
        attempt_id: str,
        session: AsyncClientSession | None = None,
        *,
        worker_id: str | None = None,
        now: datetime | None = None,
        lease_seconds: int = DEFAULT_CLAIM_LEASE_SECONDS,
    ) -> Optional[NotificationAttempt]:
        now = ensure_utc(now) or datetime.now(timezone.utc)
        token = uuid.uuid4().hex
        lease_expires = now + timedelta(seconds=lease_seconds)

        doc = await self._attempts_col.find_one_and_update(
            {
                "_id": attempt_id,
                "state": {
                    "$in": [
                        NotificationState.PENDING.value,
                        NotificationState.RETRYING.value,
                    ]
                },
            },
            {
                "$set": {
                    "state": NotificationState.SENDING.value,
                    "updated_at": now,
                    "claimed_at": now,
                    "claim_token": token,
                    "claimed_by": worker_id,
                    "lease_expires_at": lease_expires,
                },
                "$inc": {"attempt": 1},
            },
            return_document=ReturnDocument.AFTER,
            session=session,
        )
        return document_to_notification_attempt(doc) if doc else None

    async def save(
        self,
        entity: NotificationAttempt,
        session: AsyncClientSession | None = None,
    ) -> None:
        doc = notification_attempt_to_document(entity)
        existing = await self._attempts_col.find_one({"_id": entity.id}, session=session)
        if existing is not None:
            await self._attempts_col.replace_one({"_id": entity.id}, doc, session=session)
            return

        existing_dedup = await self.get_by_dedup_key(entity.dedup_key)
        if existing_dedup is not None:
            return

        try:
            await self._attempts_col.insert_one(doc, session=session)
        except DuplicateKeyError:
            pass

    async def get_thread(
        self, run_id: str, channel: NotificationChannel
    ) -> Optional[NotificationThread]:
        chan_val = channel.value if isinstance(channel, NotificationChannel) else str(channel)
        doc = await self._threads_col.find_one({"run_id": run_id, "channel": chan_val})
        return document_to_notification_thread(doc) if doc else None

    async def get_thread_by_alert(
        self, alert_id: str, channel: NotificationChannel
    ) -> Optional[NotificationThread]:
        chan_val = channel.value if isinstance(channel, NotificationChannel) else str(channel)
        doc = await self._threads_col.find_one(
            {"alert_id": alert_id, "channel": chan_val},
            sort=[("created_at", -1)],
        )
        return document_to_notification_thread(doc) if doc else None

    async def save_thread(
        self,
        thread: NotificationThread,
        session: AsyncClientSession | None = None,
    ) -> None:
        chan_val = (
            thread.channel.value
            if isinstance(thread.channel, NotificationChannel)
            else str(thread.channel)
        )
        doc = notification_thread_to_document(thread)
        await self._threads_col.replace_one(
            {
                "$or": [
                    {"_id": thread.id},
                    {"run_id": thread.run_id, "channel": chan_val},
                ]
            },
            doc,
            upsert=True,
            session=session,
        )

    async def supersede_pending_attempts(
        self,
        run_id: Optional[str] = None,
        channel: Optional[NotificationChannel] = None,
        before_phase: Optional[NotificationPhase] = None,
        *,
        alert_id: Optional[str] = None,
        newer_than_revision: Optional[int] = None,
        session: AsyncClientSession | None = None,
    ) -> int:
        now = datetime.now(timezone.utc)
        chan_val = (
            channel.value
            if isinstance(channel, NotificationChannel)
            else (str(channel) if channel else None)
        )

        if alert_id is not None and newer_than_revision is not None:
            query: dict[str, Any] = {
                "alert_id": alert_id,
                "source_revision": {"$lte": newer_than_revision},
                "state": {
                    "$in": [
                        NotificationState.PENDING.value,
                        NotificationState.RETRYING.value,
                    ]
                },
            }
            if chan_val is not None:
                query["channel"] = chan_val
            res = await self._attempts_col.update_many(
                query,
                {
                    "$set": {
                        "state": NotificationState.SUPERSEDED.value,
                        "updated_at": now,
                    }
                },
                session=session,
            )
            return res.modified_count

        if before_phase == NotificationPhase.RESOLVED:
            phases_to_supersede = [
                NotificationPhase.INITIAL.value,
                NotificationPhase.ENRICHMENT.value,
            ]
        elif before_phase == NotificationPhase.ENRICHMENT:
            phases_to_supersede = [NotificationPhase.INITIAL.value]
        else:
            return 0

        res = await self._attempts_col.update_many(
            {
                "run_id": run_id,
                "channel": chan_val,
                "phase": {"$in": phases_to_supersede},
                "state": {
                    "$in": [
                        NotificationState.PENDING.value,
                        NotificationState.RETRYING.value,
                    ]
                },
            },
            {
                "$set": {
                    "state": NotificationState.SUPERSEDED.value,
                    "updated_at": now,
                }
            },
            session=session,
        )
        return res.modified_count

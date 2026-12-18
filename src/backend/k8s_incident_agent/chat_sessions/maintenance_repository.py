"""MongoDB maintenance repository implementation for session titles, archives, and incident closures."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

from pymongo.asynchronous.database import AsyncDatabase

from k8s_incident_agent.chat_sessions.domain import (
    ActorSource,
    ChatSession,
    IncidentCase,
    IncidentStatus,
    SessionKind,
    SessionStatus,
    TitleSource,
    TitleState,
)
from k8s_incident_agent.chat_sessions.documents import (
    _ensure_utc,
    chat_session_event_to_document,
    chat_session_from_document,
    incident_from_document,
)


class MongoMaintenanceRepository:
    """Manages background maintenance workflows for chat sessions and incidents on MongoDB."""

    def __init__(self, db: AsyncDatabase) -> None:
        self.db = db

    async def claim_pending_titles(
        self, worker_id: str, now: datetime, lease_seconds: int = 300, limit: int = 10
    ) -> list[ChatSession]:
        now_utc = _ensure_utc(now)
        lease_expires = _ensure_utc(now + timedelta(seconds=lease_seconds))
        query: dict[str, Any] = {
            "title_state": {"$in": [TitleState.PENDING.value, TitleState.RETRYING.value]},
            "$or": [
                {"title_available_at": None},
                {"title_available_at": {"$lte": now_utc}},
            ],
            "$and": [
                {
                    "$or": [
                        {"lease_expires_at": None},
                        {"lease_expires_at": {"$lt": now_utc}},
                    ]
                }
            ],
        }

        claimed: list[ChatSession] = []
        cursor = self.db.chat_sessions.find(query).sort([("title_available_at", 1), ("_id", 1)]).limit(limit)
        candidate_ids = [doc["_id"] async for doc in cursor]

        for session_id in candidate_ids:
            claim_token = str(uuid4())
            res = await self.db.chat_sessions.find_one_and_update(
                {
                    "_id": session_id,
                    "$or": [
                        {"lease_expires_at": None},
                        {"lease_expires_at": {"$lt": now_utc}},
                    ],
                },
                {
                    "$set": {
                        "claim_token": claim_token,
                        "claimed_by": worker_id,
                        "lease_expires_at": lease_expires,
                        "updated_at": now_utc,
                    }
                },
                return_document=True,
            )
            if res:
                claimed.append(chat_session_from_document(res))
        return claimed

    async def complete_title(
        self,
        session_id: str,
        claim_token: str,
        title: str,
        source: TitleSource,
        now: datetime,
        llm_title_execution: dict[str, Any] | None = None,
    ) -> bool:
        now_utc = _ensure_utc(now)
        update_set: dict[str, Any] = {
            "title": title,
            "title_source": source.value if hasattr(source, "value") else str(source),
            "title_state": TitleState.READY.value,
            "claim_token": None,
            "claimed_by": None,
            "lease_expires_at": None,
            "updated_at": now_utc,
        }
        if llm_title_execution is not None:
            update_set["llm_title_execution"] = llm_title_execution

        res = await self.db.chat_sessions.update_one(
            {"_id": session_id, "claim_token": claim_token},
            {"$set": update_set},
        )
        return res.matched_count > 0

    async def retry_title(
        self,
        session_id: str,
        claim_token: str,
        now: datetime,
        error_code: str,
        max_attempts: int = 3,
        retry_delay_seconds: int = 30,
        fallback_title: str | None = None,
        llm_title_execution: dict[str, Any] | None = None,
    ) -> bool:
        now_utc = _ensure_utc(now)
        doc = await self.db.chat_sessions.find_one({"_id": session_id, "claim_token": claim_token})
        if not doc:
            return False

        attempts = int(doc.get("title_attempt", 0)) + 1
        update_set: dict[str, Any] = {
            "title_attempt": attempts,
            "claim_token": None,
            "claimed_by": None,
            "lease_expires_at": None,
            "updated_at": now_utc,
        }
        if llm_title_execution is not None:
            update_set["llm_title_execution"] = llm_title_execution

        if attempts >= max_attempts:
            update_set["title_state"] = TitleState.FAILED.value
            if fallback_title:
                update_set["title"] = fallback_title
                update_set["title_source"] = TitleSource.FALLBACK.value
        else:
            update_set["title_state"] = TitleState.RETRYING.value
            update_set["title_available_at"] = _ensure_utc(now + timedelta(seconds=retry_delay_seconds))

        res = await self.db.chat_sessions.update_one(
            {"_id": session_id, "claim_token": claim_token},
            {"$set": update_set},
        )
        return res.matched_count > 0

    async def claim_due_archives(
        self, worker_id: str, now: datetime, lease_seconds: int = 300, limit: int = 10
    ) -> list[ChatSession]:
        now_utc = _ensure_utc(now)
        lease_expires = _ensure_utc(now + timedelta(seconds=lease_seconds))
        query: dict[str, Any] = {
            "kind": SessionKind.ADHOC.value,
            "status": SessionStatus.ACTIVE.value,
            "archive_after": {"$ne": None, "$lte": now_utc},
            "$or": [
                {"lease_expires_at": None},
                {"lease_expires_at": {"$lt": now_utc}},
            ],
        }

        claimed: list[ChatSession] = []
        cursor = self.db.chat_sessions.find(query).sort("archive_after", 1).limit(limit)
        candidate_ids = [doc["_id"] async for doc in cursor]

        for session_id in candidate_ids:
            claim_token = str(uuid4())
            res = await self.db.chat_sessions.find_one_and_update(
                {
                    "_id": session_id,
                    "$or": [
                        {"lease_expires_at": None},
                        {"lease_expires_at": {"$lt": now_utc}},
                    ],
                },
                {
                    "$set": {
                        "claim_token": claim_token,
                        "claimed_by": worker_id,
                        "lease_expires_at": lease_expires,
                        "updated_at": now_utc,
                    }
                },
                return_document=True,
            )
            if res:
                claimed.append(chat_session_from_document(res))
        return claimed

    async def complete_archive(
        self, session_id: str, claim_token: str, now: datetime
    ) -> bool:
        now_utc = _ensure_utc(now)
        res = await self.db.chat_sessions.update_one(
            {"_id": session_id, "claim_token": claim_token},
            {
                "$set": {
                    "status": SessionStatus.ARCHIVED.value,
                    "archive_after": None,
                    "claim_token": None,
                    "claimed_by": None,
                    "lease_expires_at": None,
                    "updated_at": now_utc,
                }
            },
        )
        return res.matched_count > 0

    async def claim_due_incident_closures(
        self, worker_id: str, now: datetime, lease_seconds: int = 300, limit: int = 10
    ) -> list[IncidentCase]:
        now_utc = _ensure_utc(now)
        lease_expires = _ensure_utc(now + timedelta(seconds=lease_seconds))
        query: dict[str, Any] = {
            "status": IncidentStatus.RECOVERY_PENDING.value,
            "close_after": {"$ne": None, "$lte": now_utc},
            "$or": [
                {"lease_expires_at": None},
                {"lease_expires_at": {"$lt": now_utc}},
            ],
        }

        claimed: list[IncidentCase] = []
        cursor = self.db.incidents.find(query).sort("close_after", 1).limit(limit)
        candidate_ids = [doc["_id"] async for doc in cursor]

        for incident_id in candidate_ids:
            claim_token = str(uuid4())
            res = await self.db.incidents.find_one_and_update(
                {
                    "_id": incident_id,
                    "$or": [
                        {"lease_expires_at": None},
                        {"lease_expires_at": {"$lt": now_utc}},
                    ],
                },
                {
                    "$set": {
                        "claim_token": claim_token,
                        "claimed_by": worker_id,
                        "lease_expires_at": lease_expires,
                        "updated_at": now_utc,
                    }
                },
                return_document=True,
            )
            if res:
                claimed.append(incident_from_document(res))
        return claimed

    async def defer_incident_closure(
        self, incident_id: str, claim_token: str, defer_until: datetime
    ) -> bool:
        res = await self.db.incidents.update_one(
            {
                "_id": incident_id,
                "claim_token": claim_token,
                "status": IncidentStatus.RECOVERY_PENDING.value,
            },
            {
                "$set": {
                    "close_after": _ensure_utc(defer_until),
                    "claim_token": None,
                    "claimed_by": None,
                    "lease_expires_at": None,
                }
            },
        )
        return res.matched_count > 0

    async def close_incident_atomic(
        self, incident_id: str, claim_token: str, now: datetime, recovery_proof: Any | None = None
    ) -> bool:
        now_utc = _ensure_utc(now)
        inc = await self.db.incidents.find_one({
            "_id": incident_id,
            "claim_token": claim_token,
            "status": IncidentStatus.RECOVERY_PENDING.value,
        })
        if not inc:
            return False

        # Recheck attached alerts: any still FIRING?
        links = self.db.incident_alerts.find({"incident_id": incident_id})
        alert_ids = [l["alert_id"] async for l in links]

        has_firing = False
        if alert_ids:
            firing_count = await self.db.alerts.count_documents({
                "_id": {"$in": alert_ids},
                "status": "FIRING",
            })
            has_firing = firing_count > 0

        if recovery_proof is not None and getattr(recovery_proof, "is_smart_gated", False):
            if not recovery_proof.eligible:
                return False
            if not has_firing:
                # Check smart monitor state revisions
                for identity, revision in sorted(
                    recovery_proof.state_revisions,
                    key=lambda p: (p[0].source_id, p[0].segment, p[0].environment, p[0].application_id, p[0].monitor_id, p[0].entity_id),
                ):
                    state_doc = await self.db.smart_monitor_state.find_one({
                        "source_id": identity.source_id,
                        "segment": identity.segment,
                        "environment": identity.environment,
                        "application_id": identity.application_id,
                        "monitor_id": identity.monitor_id,
                        "entity_id": identity.entity_id,
                    })
                    if state_doc is None or state_doc.get("revision") != revision:
                        return False

        if has_firing:
            # Reopen incident
            await self.db.incidents.update_one(
                {"_id": incident_id},
                {
                    "$set": {
                        "status": IncidentStatus.OPEN.value,
                        "recovery_started_at": None,
                        "close_after": None,
                        "claim_token": None,
                        "claimed_by": None,
                        "lease_expires_at": None,
                        "updated_at": now_utc,
                        "last_operational_activity_at": now_utc,
                        "activity_time_estimated": False,
                    }
                },
            )
            return False

        # Close incident
        await self.db.incidents.update_one(
            {"_id": incident_id},
            {
                "$set": {
                    "status": IncidentStatus.CLOSED.value,
                    "closed_at": now_utc,
                    "claim_token": None,
                    "claimed_by": None,
                    "lease_expires_at": None,
                    "updated_at": now_utc,
                    "last_operational_activity_at": now_utc,
                    "activity_time_estimated": False,
                }
            },
        )

        # Close linked session
        sess_doc = await self.db.chat_sessions.find_one_and_update(
            {"incident_id": incident_id},
            {
                "$set": {
                    "status": SessionStatus.CLOSED.value,
                    "closed_at": now_utc,
                    "updated_at": now_utc,
                }
            },
            return_document=True,
        )
        if sess_doc:
            # Append close event
            event_doc = {
                "_id": str(uuid4()),
                "session_id": sess_doc["_id"],
                "sequence": int(sess_doc.get("next_event_sequence", 1)),
                "event_type": "incident_status_changed",
                "payload": {"status": "CLOSED", "incident_id": incident_id},
                "actor_source": ActorSource.SYSTEM.value,
                "actor_id": "system",
                "created_at": now_utc,
            }
            await self.db.chat_session_events.insert_one(event_doc)

        return True

    async def recover_expired_maintenance_claims(self, now: datetime) -> int:
        now_utc = _ensure_utc(now)
        inc_res = await self.db.incidents.update_many(
            {
                "lease_expires_at": {"$ne": None, "$lte": now_utc},
            },
            {
                "$set": {
                    "claim_token": None,
                    "claimed_by": None,
                    "lease_expires_at": None,
                    "updated_at": now_utc,
                }
            },
        )
        sess_res = await self.db.chat_sessions.update_many(
            {
                "lease_expires_at": {"$ne": None, "$lte": now_utc},
            },
            {
                "$set": {
                    "claim_token": None,
                    "claimed_by": None,
                    "lease_expires_at": None,
                    "updated_at": now_utc,
                }
            },
        )
        return inc_res.modified_count + sess_res.modified_count

    async def next_maintenance_due_at(self) -> datetime | None:
        inc_doc = await self.db.incidents.find_one(
            {"status": IncidentStatus.RECOVERY_PENDING.value, "close_after": {"$ne": None}},
            sort=[("close_after", 1)],
        )
        sess_arch = await self.db.chat_sessions.find_one(
            {"kind": SessionKind.ADHOC.value, "status": SessionStatus.ACTIVE.value, "archive_after": {"$ne": None}},
            sort=[("archive_after", 1)],
        )
        sess_title = await self.db.chat_sessions.find_one(
            {
                "title_state": {"$in": [TitleState.PENDING.value, TitleState.RETRYING.value]},
                "title_available_at": {"$ne": None},
            },
            sort=[("title_available_at", 1)],
        )

        candidates = [
            _ensure_utc(inc_doc["close_after"]) if inc_doc else None,
            _ensure_utc(sess_arch["archive_after"]) if sess_arch else None,
            _ensure_utc(sess_title["title_available_at"]) if sess_title else None,
        ]
        valid = [c for c in candidates if c is not None]
        return min(valid) if valid else None

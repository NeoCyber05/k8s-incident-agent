"""MongoDB-backed repository for IncidentCase and alert attachments."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any
import uuid

from pymongo.asynchronous.client_session import AsyncClientSession
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import DuplicateKeyError

from k8s_incident_agent.alerts.domain import AlertRecord
from k8s_incident_agent.chat_sessions.documents import (
    chat_session_from_document,
    chat_session_to_document,
    incident_alert_from_document,
    incident_alert_to_document,
    incident_from_document,
    incident_to_document,
)
from k8s_incident_agent.chat_sessions.domain import (
    ChatSession,
    IncidentAlert,
    IncidentCase,
    IncidentStatus,
)
from k8s_incident_agent.platform_kernel.live_events import publish_live_event


def _ensure_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


@dataclass(frozen=True)
class IncidentAttachment:
    incident: IncidentCase
    session: ChatSession
    created: bool


class IncidentRepository:
    """Manages IncidentCase aggregates, correlation uniqueness, and alert attachments on MongoDB."""

    def __init__(self, db: AsyncDatabase) -> None:
        self.db = db

    def _mark_activity(self, incident: IncidentCase, at: datetime) -> None:
        at_utc = _ensure_utc(at)
        curr = _ensure_utc(incident.last_operational_activity_at) or _ensure_utc(incident.opened_at)
        if curr is None or (at_utc is not None and at_utc > curr):
            incident.last_operational_activity_at = at_utc
        incident.activity_time_estimated = False

    async def attach_alert(
        self,
        *,
        alert: AlertRecord,
        correlation_key: str,
        title: str,
        now: datetime,
        session: AsyncClientSession | None = None,
    ) -> IncidentAttachment:
        """Attach an alert to an existing open/recovering incident, or create a new incident case and chat session.

        Guarantees deterministic correlation and handles concurrent insertion races atomically.
        """
        now = _ensure_utc(now) or datetime.now(timezone.utc)
        active_statuses = [IncidentStatus.OPEN.value, IncidentStatus.RECOVERY_PENDING.value]

        # 1. Look for existing active incident with correlation_key
        doc = await self.db.incidents.find_one(
            {"correlation_key": correlation_key, "status": {"$in": active_statuses}},
            session=session,
        )

        if doc is not None:
            incident = incident_from_document(doc)
            if incident.status == IncidentStatus.RECOVERY_PENDING:
                incident.status = IncidentStatus.OPEN
                incident.recovery_started_at = None
                incident.close_after = None
                incident.updated_at = now
                self._mark_activity(incident, now)

            # Link alert
            link_id = f"{incident.id}:{alert.id}"
            link_doc = await self.db.incident_alerts.find_one({"_id": link_id}, session=session)
            if link_doc is not None:
                link = incident_alert_from_document(link_doc)
                was_resolved = link.resolved_at is not None
                link.touch(now, version=getattr(alert, "version", 1))
                if was_resolved:
                    self._mark_activity(incident, now)
                await self.db.incident_alerts.replace_one(
                    {"_id": link_id},
                    incident_alert_to_document(link),
                    session=session,
                )
            else:
                link = IncidentAlert(
                    incident_id=incident.id,
                    alert_id=alert.id,
                    fingerprint_snapshot=alert.fingerprint,
                    alert_version_snapshot=getattr(alert, "version", 1),
                    correlation_rule="fingerprint",
                    attached_at=now,
                    last_seen_at=now,
                )
                await self.db.incident_alerts.insert_one(
                    incident_alert_to_document(link),
                    session=session,
                )
                self._mark_activity(incident, now)

            # Persist updated incident
            incident.updated_at = now
            await self.db.incidents.replace_one(
                {"_id": incident.id},
                incident_to_document(incident),
                session=session,
            )

            # Ensure chat session exists
            sess_doc = await self.db.chat_sessions.find_one({"incident_id": incident.id}, session=session)
            if sess_doc is not None:
                chat_sess = chat_session_from_document(sess_doc)
                chat_sess.last_activity_at = now
                await self.db.chat_sessions.update_one(
                    {"_id": chat_sess.id},
                    {"$set": {"last_activity_at": now}},
                    session=session,
                )
            else:
                chat_sess = ChatSession.for_incident(
                    incident_id=incident.id,
                    title=title,
                    now=now,
                    primary_target_id=incident.primary_target_id,
                )
                await self.db.chat_sessions.insert_one(
                    chat_session_to_document(chat_sess),
                    session=session,
                )

            await publish_live_event(
                self.db,
                session,
                "incident.updated",
                {"incident_id": incident.id, "status": incident.status.value},
            )
            return IncidentAttachment(incident=incident, session=chat_sess, created=False)

        # 2. No active incident: create new incident and session atomically
        primary_target = None
        if hasattr(alert, "labels") and isinstance(alert.labels, dict):
            primary_target = alert.labels.get("application_id")
        if not primary_target and hasattr(alert, "service"):
            primary_target = alert.service

        incident = IncidentCase.open(
            correlation_key=correlation_key,
            title=title,
            primary_target_id=primary_target,
            now=now,
        )

        try:
            await self.db.incidents.insert_one(
                incident_to_document(incident),
                session=session,
            )
        except DuplicateKeyError:
            # Race condition: concurrent transaction just created active incident with this correlation_key
            doc = await self.db.incidents.find_one(
                {"correlation_key": correlation_key, "status": {"$in": active_statuses}},
                session=session,
            )
            if doc is None:
                raise
            incident = incident_from_document(doc)
            link_id = f"{incident.id}:{alert.id}"
            link_doc = await self.db.incident_alerts.find_one({"_id": link_id}, session=session)
            if link_doc is None:
                link = IncidentAlert(
                    incident_id=incident.id,
                    alert_id=alert.id,
                    fingerprint_snapshot=alert.fingerprint,
                    alert_version_snapshot=getattr(alert, "version", 1),
                    correlation_rule="fingerprint",
                    attached_at=now,
                    last_seen_at=now,
                )
                await self.db.incident_alerts.insert_one(
                    incident_alert_to_document(link),
                    session=session,
                )
            self._mark_activity(incident, now)
            await self.db.incidents.replace_one(
                {"_id": incident.id},
                incident_to_document(incident),
                session=session,
            )

            sess_doc = await self.db.chat_sessions.find_one({"incident_id": incident.id}, session=session)
            if sess_doc is not None:
                chat_sess = chat_session_from_document(sess_doc)
            else:
                chat_sess = ChatSession.for_incident(
                    incident_id=incident.id,
                    title=title,
                    now=now,
                    primary_target_id=incident.primary_target_id,
                )
                await self.db.chat_sessions.insert_one(
                    chat_session_to_document(chat_sess),
                    session=session,
                )

            await publish_live_event(
                self.db,
                session,
                "incident.updated",
                {"incident_id": incident.id, "status": incident.status.value},
            )
            return IncidentAttachment(incident=incident, session=chat_sess, created=False)

        # Successfully inserted new incident: create link and session
        link = IncidentAlert(
            incident_id=incident.id,
            alert_id=alert.id,
            fingerprint_snapshot=alert.fingerprint,
            alert_version_snapshot=getattr(alert, "version", 1),
            correlation_rule="fingerprint",
            attached_at=now,
            last_seen_at=now,
        )
        await self.db.incident_alerts.insert_one(
            incident_alert_to_document(link),
            session=session,
        )

        chat_sess = ChatSession.for_incident(
            incident_id=incident.id,
            title=title,
            now=now,
            primary_target_id=primary_target,
        )
        await self.db.chat_sessions.insert_one(
            chat_session_to_document(chat_sess),
            session=session,
        )

        await publish_live_event(
            self.db,
            session,
            "incident.updated",
            {"incident_id": incident.id, "status": incident.status.value},
        )
        return IncidentAttachment(incident=incident, session=chat_sess, created=True)

    async def mark_alert_resolved(
        self,
        alert_id: str,
        now: datetime,
        grace_seconds: int = 600,
        session: AsyncClientSession | None = None,
    ) -> IncidentCase | None:
        """Mark an attached alert as resolved.

        If all attached alerts for this incident are resolved and the incident is OPEN,
        transitions it to RECOVERY_PENDING with close_after = now + grace_seconds.
        """
        now = _ensure_utc(now) or datetime.now(timezone.utc)
        active_statuses = [IncidentStatus.OPEN.value, IncidentStatus.RECOVERY_PENDING.value]

        # Find link for alert
        links_cursor = self.db.incident_alerts.find({"alert_id": alert_id}, session=session)
        links = [incident_alert_from_document(d) async for d in links_cursor]
        if not links:
            return None

        for link in links:
            inc_doc = await self.db.incidents.find_one(
                {"_id": link.incident_id, "status": {"$in": active_statuses}},
                session=session,
            )
            if inc_doc is None:
                continue

            incident = incident_from_document(inc_doc)
            link.mark_resolved(now)
            await self.db.incident_alerts.replace_one(
                {"_id": f"{link.incident_id}:{link.alert_id}"},
                incident_alert_to_document(link),
                session=session,
            )
            self._mark_activity(incident, now)

            # Check if any alert is still firing
            still_firing_count = await self.db.incident_alerts.count_documents(
                {"incident_id": incident.id, "resolved_at": None},
                session=session,
            )

            if still_firing_count == 0 and incident.status == IncidentStatus.OPEN:
                incident.begin_recovery(now, grace_seconds)

            incident.updated_at = now
            await self.db.incidents.replace_one(
                {"_id": incident.id},
                incident_to_document(incident),
                session=session,
            )

            await publish_live_event(
                self.db,
                session,
                "incident.updated",
                {"incident_id": incident.id, "status": incident.status.value},
            )
            return incident

        return None

    async def reopen_for_alert(
        self,
        alert_id: str,
        now: datetime,
        session: AsyncClientSession | None = None,
    ) -> IncidentCase | None:
        """If the linked incident is in RECOVERY_PENDING, cancel recovery and return to OPEN.

        Never reopens a CLOSED incident.
        """
        now = _ensure_utc(now) or datetime.now(timezone.utc)
        links_cursor = self.db.incident_alerts.find({"alert_id": alert_id}, session=session)
        links = [incident_alert_from_document(d) async for d in links_cursor]
        if not links:
            return None

        for link in links:
            inc_doc = await self.db.incidents.find_one(
                {"_id": link.incident_id, "status": IncidentStatus.RECOVERY_PENDING.value},
                session=session,
            )
            if inc_doc is None:
                continue

            incident = incident_from_document(inc_doc)
            incident.reopen(now)
            self._mark_activity(incident, now)
            await self.db.incidents.replace_one(
                {"_id": incident.id},
                incident_to_document(incident),
                session=session,
            )

            await publish_live_event(
                self.db,
                session,
                "incident.updated",
                {"incident_id": incident.id, "status": incident.status.value},
            )
            return incident

        return None

    async def get_current_for_alert(
        self,
        alert_id: str,
        session: AsyncClientSession | None = None,
    ) -> IncidentCase | None:
        """Find the currently relevant incident for an alert (active preferred, otherwise latest)."""
        links_cursor = (
            self.db.incident_alerts.find({"alert_id": alert_id}, session=session)
            .sort([("attached_at", -1)])
        )
        links = [incident_alert_from_document(d) async for d in links_cursor]
        if not links:
            return None

        incidents: list[IncidentCase] = []
        for link in links:
            inc_doc = await self.db.incidents.find_one({"_id": link.incident_id}, session=session)
            if inc_doc is not None:
                incidents.append(incident_from_document(inc_doc))

        if not incidents:
            return None

        def rank(inc: IncidentCase) -> int:
            if inc.status == IncidentStatus.OPEN:
                return 1
            if inc.status == IncidentStatus.RECOVERY_PENDING:
                return 2
            return 3

        incidents.sort(key=rank)
        return incidents[0]

    async def get(
        self,
        incident_id: str,
        for_update: bool = False,
        session: AsyncClientSession | None = None,
    ) -> IncidentCase | None:
        doc = await self.db.incidents.find_one({"_id": incident_id}, session=session)
        return incident_from_document(doc) if doc else None

    async def save(
        self,
        incident: IncidentCase,
        session: AsyncClientSession | None = None,
    ) -> None:
        incident.updated_at = _ensure_utc(datetime.now(timezone.utc))
        await self.db.incidents.replace_one(
            {"_id": incident.id},
            incident_to_document(incident),
            upsert=True,
            session=session,
        )

    async def claim_due_incident_closures(
        self,
        worker_id: str,
        now: datetime,
        lease_seconds: int = 300,
        limit: int = 10,
        session: AsyncClientSession | None = None,
    ) -> list[IncidentCase]:
        now_utc = _ensure_utc(now) or datetime.now(timezone.utc)
        query = {
            "status": IncidentStatus.RECOVERY_PENDING.value,
            "close_after": {"$ne": None, "$lte": now_utc},
            "$or": [
                {"lease_expires_at": None},
                {"lease_expires_at": {"$lt": now_utc}},
            ],
        }
        cursor = self.db.incidents.find(query, session=session).sort([("close_after", 1)]).limit(limit)
        candidates = [incident_from_document(d) async for d in cursor]

        claimed: list[IncidentCase] = []
        for inc in candidates:
            token = str(uuid.uuid4())
            expiry = now_utc + timedelta(seconds=lease_seconds)
            res = await self.db.incidents.find_one_and_update(
                {
                    "_id": inc.id,
                    "status": IncidentStatus.RECOVERY_PENDING.value,
                    "$or": [
                        {"lease_expires_at": None},
                        {"lease_expires_at": {"$lt": now_utc}},
                    ],
                },
                {
                    "$set": {
                        "claim_token": token,
                        "claimed_by": worker_id,
                        "lease_expires_at": expiry,
                        "updated_at": now_utc,
                    }
                },
                return_document=True,
                session=session,
            )
            if res:
                claimed.append(incident_from_document(res))

        return claimed

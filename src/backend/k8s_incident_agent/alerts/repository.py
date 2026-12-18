"""MongoDB repository for operational alerts."""

from __future__ import annotations

from typing import List, Optional, Tuple

from pymongo.asynchronous.client_session import AsyncClientSession
from pymongo.asynchronous.database import AsyncDatabase

from k8s_incident_agent.alerts.documents import alert_from_document, alert_to_document
from k8s_incident_agent.alerts.domain import AlertRecord, compute_alert_content_hash


class AlertRepository:
    def __init__(self, db: AsyncDatabase):
        self.db = db

    async def get_by_id(
        self,
        alert_id: str,
        for_update: bool = False,
        session: AsyncClientSession | None = None,
    ) -> Optional[AlertRecord]:
        doc = await self.db.alerts.find_one({"_id": alert_id}, session=session)
        return alert_from_document(doc) if doc else None

    async def get_by_fingerprint(
        self,
        fingerprint: str,
        for_update: bool = False,
        session: AsyncClientSession | None = None,
    ) -> Optional[AlertRecord]:
        doc = await self.db.alerts.find_one({"fingerprint": fingerprint}, session=session)
        return alert_from_document(doc) if doc else None

    async def save(
        self,
        entity: AlertRecord,
        session: AsyncClientSession | None = None,
    ) -> None:
        if not entity.content_hash:
            entity.content_hash = compute_alert_content_hash(
                severity=entity.severity,
                service=entity.service,
                environment=entity.environment,
                labels=entity.labels,
                annotations=entity.annotations,
            )

        doc = alert_to_document(entity)
        await self.db.alerts.replace_one(
            {"_id": entity.id},
            doc,
            upsert=True,
            session=session,
        )

    async def list_alerts(
        self,
        service: Optional[str] = None,
        environment: Optional[str] = None,
        status: Optional[str] = None,
        severity: Optional[str] = None,
        limit: int = 50,
        cursor: Optional[str] = None,
        session: AsyncClientSession | None = None,
    ) -> Tuple[List[AlertRecord], Optional[str], int]:
        query_filter: dict = {}
        if service:
            query_filter["service"] = service
        if environment:
            query_filter["environment"] = environment
        if status:
            query_filter["status"] = status
        if severity:
            query_filter["severity"] = severity

        total = await self.db.alerts.count_documents(query_filter, session=session)

        paginated_filter = dict(query_filter)
        if cursor:
            cursor_doc = await self.db.alerts.find_one({"_id": cursor}, session=session)
            if cursor_doc is not None and "received_at" in cursor_doc:
                paginated_filter["$or"] = [
                    {"received_at": {"$lt": cursor_doc["received_at"]}},
                    {
                        "received_at": cursor_doc["received_at"],
                        "_id": {"$lt": cursor},
                    },
                ]
            else:
                paginated_filter["_id"] = {"$lt": cursor}

        sort_criteria = [("received_at", -1), ("_id", -1)]
        cursor_res = (
            self.db.alerts.find(paginated_filter, session=session)
            .sort(sort_criteria)
            .limit(limit + 1)
        )

        docs = [d async for d in cursor_res]
        next_cursor = None
        if len(docs) > limit:
            docs = docs[:limit]
            next_cursor = docs[-1]["_id"]

        records = [alert_from_document(d) for d in docs]
        return records, next_cursor, total

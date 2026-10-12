"""Writes field snapshots to ``its_telemetry`` and reads single-node samples back."""

from __future__ import annotations

from typing import Any

from pymongo.asynchronous.database import AsyncDatabase

from aiops_its.its.readings import FieldSnapshot
from aiops_its.its.telemetry.documents import TELEMETRY_COLLECTION, snapshot_documents


class TelemetryRepository:
    def __init__(self, db: AsyncDatabase) -> None:
        self.collection = db[TELEMETRY_COLLECTION]

    async def insert_snapshot(self, snapshot: FieldSnapshot) -> int:
        docs = snapshot_documents(snapshot)
        if not docs:
            return 0
        # Unordered: one bad measurement must not drop the rest of the snapshot.
        result = await self.collection.insert_many(docs, ordered=False)
        return len(result.inserted_ids)

    async def latest(self, node_id: str) -> dict[str, Any] | None:
        return await self.collection.find_one(
            {"meta.id": node_id}, sort=[("ts", -1)], projection={"_id": 0}
        )

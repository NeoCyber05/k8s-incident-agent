"""``its_assets`` writes (projection) and geospatial reads.

Pipeline/filter builders are pure so tests can ``explain()`` exactly what runs.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from pymongo import ReplaceOne
from pymongo.asynchronous.client_session import AsyncClientSession
from pymongo.asynchronous.database import AsyncDatabase

from aiops_its.its.assets.documents import asset_documents
from aiops_its.its.assets.schema import ASSETS_COLLECTION
from aiops_its.its.topology import Topology

PUBLIC_FIELDS: dict[str, Any] = {
    "_id": 0,
    "id": "$_id",
    "kind": 1,
    "site_id": 1,
    "display_name": 1,
    "device_type": 1,
    "lon": {"$arrayElemAt": ["$location.coordinates", 0]},
    "lat": {"$arrayElemAt": ["$location.coordinates", 1]},
}


def _node_filter(kinds: Sequence[str], device_types: Sequence[str] = (), exclude: Sequence[str] = ()) -> dict[str, Any]:
    query: dict[str, Any] = {}
    if kinds:
        query["kind"] = {"$in": list(kinds)}
    if device_types:
        query["device_type"] = {"$in": list(device_types)}
    if exclude:
        query["_id"] = {"$nin": list(exclude)}
    return query


def nearby_pipeline(
    lon: float,
    lat: float,
    *,
    radius_m: float,
    kinds: Sequence[str],
    device_types: Sequence[str],
    exclude: Sequence[str],
    limit: int,
) -> list[dict[str, Any]]:
    return [
        {
            "$geoNear": {
                "near": {"type": "Point", "coordinates": [lon, lat]},
                "key": "location",
                "distanceField": "distance_m",
                "maxDistance": radius_m,
                "spherical": True,
                "query": _node_filter(kinds, device_types, exclude),
            }
        },
        {"$limit": limit},
        {"$project": {**PUBLIC_FIELDS, "distance_m": {"$round": ["$distance_m", 1]}}},
    ]


def along_filter(area: Sequence[dict[str, Any]], *, kinds: Sequence[str]) -> dict[str, Any]:
    # The kind predicate goes inside every branch so each branch can use location_kind.
    kind = _node_filter(kinds)
    return {"$or": [{**clause, **kind} for clause in area]}


class AssetRepository:
    def __init__(self, db: AsyncDatabase) -> None:
        self.collection = db[ASSETS_COLLECTION]

    async def replace_projection(
        self, topology: Topology, revision: int, *, session: AsyncClientSession | None = None
    ) -> None:
        """Make the collection equal the topology.

        Not atomic on its own: pass a transaction session, or call only when
        no concurrent writer exists.
        """
        docs = asset_documents(topology, revision)
        if docs:
            await self.collection.bulk_write(
                [ReplaceOne({"_id": doc["_id"]}, doc, upsert=True) for doc in docs], ordered=False, session=session
            )
        await self.collection.delete_many({"_id": {"$nin": [doc["_id"] for doc in docs]}}, session=session)

    async def location_of(self, node_id: str) -> tuple[float, float] | None:
        doc = await self.collection.find_one({"_id": node_id}, projection={"location": 1})
        if doc is None or "location" not in doc:
            return None
        lon, lat = doc["location"]["coordinates"]
        return float(lon), float(lat)

    async def nearby(
        self,
        lon: float,
        lat: float,
        *,
        radius_m: float,
        kinds: Sequence[str] = (),
        device_types: Sequence[str] = (),
        exclude: Sequence[str] = (),
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        pipeline = nearby_pipeline(
            lon, lat, radius_m=radius_m, kinds=kinds, device_types=device_types, exclude=exclude, limit=limit
        )
        cursor = await self.collection.aggregate(pipeline)
        return await cursor.to_list()

    async def along(self, area: Sequence[dict[str, Any]], *, kinds: Sequence[str] = ()) -> list[dict[str, Any]]:
        """Unordered; callers sort."""
        if not area:
            return []
        cursor = self.collection.find(along_filter(area, kinds=kinds), projection=PUBLIC_FIELDS)
        return await cursor.to_list()

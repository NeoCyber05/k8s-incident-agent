"""Operational analytics over ``its_telemetry`` (Aggregation Pipeline + window functions).

Pipeline builders are pure so tests can ``explain()`` exactly what the API runs.
Ranges are half-open: ``start <= ts < end``.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pymongo.asynchronous.database import AsyncDatabase

from aiops_its.its.telemetry.documents import TELEMETRY_COLLECTION


def _range(start: datetime, end: datetime) -> dict[str, Any]:
    return {"$gte": start, "$lt": end}


def _trailing(window_seconds: int) -> dict[str, Any]:
    return {"range": [-window_seconds, 0], "unit": "second"}


def device_trend_pipeline(device_id: str, start: datetime, end: datetime, window_seconds: int) -> list[dict[str, Any]]:
    window = _trailing(window_seconds)
    return [
        {"$match": {"meta.id": device_id, "meta.kind": "device", "ts": _range(start, end)}},
        {
            "$setWindowFields": {
                "sortBy": {"ts": 1},
                "output": {
                    "bitrate_avg": {"$avg": "$bitrate_kbps", "window": window},
                    "frame_drop_avg": {"$avg": "$frame_drop_ratio", "window": window},
                    "up_ratio": {"$avg": {"$cond": ["$up", 1, 0]}, "window": window},
                },
            }
        },
        {
            "$project": {
                "_id": 0,
                "ts": 1,
                "up": 1,
                "bitrate_kbps": 1,
                "fps": 1,
                "frame_drop_ratio": 1,
                "bitrate_avg": 1,
                "frame_drop_avg": 1,
                "up_ratio": 1,
            }
        },
    ]


def site_availability_pipeline(start: datetime, end: datetime) -> list[dict[str, Any]]:
    return [
        {"$match": {"meta.kind": "device", "ts": _range(start, end)}},
        {
            "$group": {
                "_id": {"site": "$meta.site", "device": "$meta.id"},
                "samples": {"$sum": 1},
                "up": {"$sum": {"$cond": ["$up", 1, 0]}},
            }
        },
        {
            "$group": {
                "_id": "$_id.site",
                "devices": {"$sum": 1},
                "samples": {"$sum": "$samples"},
                "up_samples": {"$sum": "$up"},
                "worst_device_availability": {"$min": {"$divide": ["$up", "$samples"]}},
            }
        },
        {
            "$project": {
                "_id": 0,
                "site": "$_id",
                "devices": 1,
                "samples": 1,
                "availability": {"$divide": ["$up_samples", "$samples"]},
                "worst_device_availability": 1,
            }
        },
        {"$sort": {"availability": 1, "site": 1}},
    ]


def battery_forecast_pipeline(cabinet_id: str, start: datetime, end: datetime, window_seconds: int) -> list[dict[str, Any]]:
    draining = {
        "$and": [
            {"$eq": ["$power_supply_ok", False]},
            {"$ne": ["$drain_per_hour", None]},
            {"$lt": ["$drain_per_hour", 0]},
        ]
    }
    return [
        {
            "$match": {
                "meta.id": cabinet_id,
                "meta.kind": "cabinet",
                "ts": _range(start, end),
                # Unreachable cabinets carry no battery reading; keep them out of the slope.
                "ups_battery_ratio": {"$exists": True},
            }
        },
        {
            "$setWindowFields": {
                "sortBy": {"ts": 1},
                "output": {
                    "drain_per_hour": {
                        "$derivative": {"input": "$ups_battery_ratio", "unit": "hour"},
                        "window": _trailing(window_seconds),
                    }
                },
            }
        },
        {"$sort": {"ts": -1}},
        {"$limit": 1},
        {
            "$project": {
                "_id": 0,
                "ts": 1,
                "ups_battery_ratio": 1,
                "power_supply_ok": 1,
                "drain_per_hour": 1,
                "hours_to_empty": {
                    "$cond": [
                        draining,
                        {"$divide": ["$ups_battery_ratio", {"$multiply": [-1, "$drain_per_hour"]}]},
                        None,
                    ]
                },
            }
        },
    ]


async def _run(db: AsyncDatabase, pipeline: list[dict[str, Any]]) -> list[dict[str, Any]]:
    cursor = await db[TELEMETRY_COLLECTION].aggregate(pipeline)
    return await cursor.to_list()


async def device_trend(
    db: AsyncDatabase, device_id: str, *, start: datetime, end: datetime, window_seconds: int
) -> list[dict[str, Any]]:
    return await _run(db, device_trend_pipeline(device_id, start, end, window_seconds))


async def site_availability(db: AsyncDatabase, *, start: datetime, end: datetime) -> list[dict[str, Any]]:
    return await _run(db, site_availability_pipeline(start, end))


async def battery_forecast(
    db: AsyncDatabase, cabinet_id: str, *, start: datetime, end: datetime, window_seconds: int
) -> dict[str, Any] | None:
    rows = await _run(db, battery_forecast_pipeline(cabinet_id, start, end, window_seconds))
    return rows[0] if rows else None

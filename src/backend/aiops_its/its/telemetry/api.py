"""Collector ingest and operational analytics for ITS telemetry history."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Path, Query
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from pymongo.asynchronous.database import AsyncDatabase

from aiops_its.its.inventory.api import ID_PATTERN, require_enabled
from aiops_its.its.readings import FieldSnapshot
from aiops_its.its.telemetry import analytics
from aiops_its.its.telemetry.repository import TelemetryRepository
from aiops_its.platform_kernel.config import settings
from aiops_its.platform_kernel.mongo import get_mongo_database
from aiops_its.platform_kernel.security import verify_bearer_token

telemetry_router = APIRouter(
    prefix="/api/v1/its/telemetry", tags=["its-telemetry"], dependencies=[Depends(require_enabled)]
)


async def require_telemetry_ingest(authorization: str | None = Header(None)) -> None:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing or invalid Authorization header")
    token = authorization.split("Bearer ", 1)[1].strip()
    if not verify_bearer_token(token, settings.ITS_TELEMETRY_INGEST_TOKEN or ""):
        raise HTTPException(status_code=401, detail="Invalid telemetry ingest token")


class _StrictReading(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class _DeviceReading(_StrictReading):
    device_id: str
    device_type: str
    site: str
    cabinet_id: str
    switch_id: str
    port: str
    up: bool
    poe_watts: float = 0.0
    bitrate_kbps: float | None = None
    baseline_bitrate_kbps: float | None = None
    fps: float | None = None
    frame_drop_ratio: float | None = None
    rtsp_response_latency_seconds: float | None = None
    rtsp_latency_observed_at: float | None = None
    metrics: dict[str, float] = Field(default_factory=dict)
    host_reachable: bool | None = None


class _CabinetReading(_StrictReading):
    cabinet_id: str
    site: str
    power_supply_ok: bool
    ups_battery_ratio: float
    temperature_celsius: float
    fan_rpm: float
    reachable: bool = True


class _SwitchReading(_StrictReading):
    switch_id: str
    site: str
    cabinet_id: str
    up: bool


class _UplinkReading(_StrictReading):
    uplink_id: str
    site: str
    up: bool


class _Snapshot(_StrictReading):
    taken_at: float
    devices: list[_DeviceReading] = Field(default_factory=list)
    cabinets: list[_CabinetReading] = Field(default_factory=list)
    switches: list[_SwitchReading] = Field(default_factory=list)
    uplinks: list[_UplinkReading] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)


class SnapshotIngest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    snapshot: dict[str, Any]


def _window(duration: timedelta) -> tuple[datetime, datetime]:
    end = datetime.now(timezone.utc)
    return end - duration, end


@telemetry_router.post("/snapshots", status_code=202, dependencies=[Depends(require_telemetry_ingest)])
async def ingest_snapshot(body: SnapshotIngest, db: AsyncDatabase = Depends(get_mongo_database)) -> dict[str, int]:
    try:
        validated = _Snapshot.model_validate(body.snapshot)
        # Mongo stores a datetime: a finite number can still overflow that conversion.
        datetime.fromtimestamp(validated.taken_at, tz=timezone.utc)
        snapshot = FieldSnapshot.from_dict(validated.model_dump())
    except (ValidationError, KeyError, TypeError, ValueError, OverflowError, OSError) as exc:
        # Text keeps NaN/Inf validation errors JSON serializable as well.
        raise HTTPException(status_code=422, detail=f"Invalid field snapshot: {exc}") from exc
    return {"inserted": await TelemetryRepository(db).insert_snapshot(snapshot)}


@telemetry_router.get("/devices/{device_id}/trend")
async def device_trend(
    device_id: str = Path(pattern=ID_PATTERN),
    minutes: int = Query(60, ge=1, le=24 * 60),
    window_seconds: int = Query(300, ge=10, le=3600),
    db: AsyncDatabase = Depends(get_mongo_database),
) -> dict[str, Any]:
    start, end = _window(timedelta(minutes=minutes))
    points = await analytics.device_trend(db, device_id, start=start, end=end, window_seconds=window_seconds)
    return {"device_id": device_id, "start": start, "end": end, "window_seconds": window_seconds, "points": points}


@telemetry_router.get("/sites/availability")
async def site_availability(
    hours: int = Query(24, ge=1, le=7 * 24),
    db: AsyncDatabase = Depends(get_mongo_database),
) -> dict[str, Any]:
    start, end = _window(timedelta(hours=hours))
    return {"start": start, "end": end, "sites": await analytics.site_availability(db, start=start, end=end)}


@telemetry_router.get("/cabinets/{cabinet_id}/battery-forecast")
async def battery_forecast(
    cabinet_id: str = Path(pattern=ID_PATTERN),
    minutes: int = Query(120, ge=5, le=24 * 60),
    window_seconds: int = Query(1800, ge=60, le=6 * 3600),
    db: AsyncDatabase = Depends(get_mongo_database),
) -> dict[str, Any]:
    start, end = _window(timedelta(minutes=minutes))
    forecast = await analytics.battery_forecast(db, cabinet_id, start=start, end=end, window_seconds=window_seconds)
    if forecast is None:
        raise HTTPException(status_code=404, detail=f"No battery telemetry for {cabinet_id} in the last {minutes} min")
    return {"cabinet_id": cabinet_id, "window_seconds": window_seconds, "forecast": forecast}

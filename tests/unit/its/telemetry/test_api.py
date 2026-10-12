from __future__ import annotations

import json
import time
from unittest.mock import AsyncMock

from fastapi import FastAPI
import httpx
import pytest

from aiops_its.its.readings import CabinetReading, DeviceReading, FieldSnapshot
from aiops_its.its.telemetry import api as telemetry_api
from aiops_its.its.telemetry.documents import TELEMETRY_COLLECTION
from aiops_its.its.telemetry.schema import telemetry_collection_spec
from aiops_its.platform_kernel.config import settings
from aiops_its.platform_kernel.mongo import get_mongo_database
from aiops_its.platform_kernel.mongo_schema import ensure_schema

TOKEN = "telemetry-test-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
PREFIX = "/api/v1/its/telemetry"


@pytest.fixture
async def client(mongo_db, monkeypatch):
    monkeypatch.setattr(settings, "ITS_MODULE_ENABLED", True)
    monkeypatch.setattr(settings, "ITS_TELEMETRY_INGEST_TOKEN", TOKEN)
    await ensure_schema(mongo_db, (telemetry_collection_spec(7 * 24 * 3600),))
    app = FastAPI()
    app.include_router(telemetry_api.telemetry_router)
    app.dependency_overrides[get_mongo_database] = lambda: mongo_db
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as http:
        yield http


def _snapshot(taken_at: float) -> dict:
    return FieldSnapshot(
        taken_at=taken_at,
        devices=(DeviceReading(device_id="CAM-01", device_type="camera", site="s1", cabinet_id="CB-01",
                               switch_id="SW-01", port="1", up=True, bitrate_kbps=4000.0, frame_drop_ratio=0.0),),
        cabinets=(CabinetReading(cabinet_id="CB-01", site="s1", power_supply_ok=True,
                                 ups_battery_ratio=1.0, temperature_celsius=30.0, fan_rpm=2000.0),),
    ).to_dict()


@pytest.mark.parametrize("authorization", [None, "Bearer wrong", "Basic token", "Bearer "])
async def test_ingest_requires_the_ingest_token(client, authorization):
    headers = {} if authorization is None else {"Authorization": authorization}
    response = await client.post(f"{PREFIX}/snapshots", json={"snapshot": _snapshot(time.time())}, headers=headers)
    assert response.status_code == 401


async def test_empty_configured_token_fails_closed(client, monkeypatch):
    monkeypatch.setattr(settings, "ITS_TELEMETRY_INGEST_TOKEN", "")
    response = await client.post(f"{PREFIX}/snapshots", json={"snapshot": _snapshot(time.time())}, headers=AUTH)
    assert response.status_code == 401


async def test_ingest_stores_measurements(client, mongo_db):
    response = await client.post(f"{PREFIX}/snapshots", json={"snapshot": _snapshot(time.time())}, headers=AUTH)
    assert response.status_code == 202
    assert response.json() == {"inserted": 2}
    assert await mongo_db[TELEMETRY_COLLECTION].count_documents({}) == 2


async def test_malformed_snapshot_is_rejected(client):
    response = await client.post(f"{PREFIX}/snapshots", json={"snapshot": {"taken_at": time.time(), "devices": [{"device_id": "CAM-01"}]}}, headers=AUTH)
    assert response.status_code == 422


@pytest.mark.parametrize("group,field,value", [
    ("devices", "up", "false"), ("devices", "up", 1),
    ("devices", "bitrate_kbps", "4000"), ("devices", "fps", True),
    ("devices", "metrics", {"latency": "slow"}),
    ("cabinets", "power_supply_ok", "yes"), ("cabinets", "reachable", 0),
    ("cabinets", "ups_battery_ratio", "full"),
])
async def test_invalid_reading_types_are_422_without_writes(client, mongo_db, group, field, value):
    snapshot = _snapshot(time.time())
    snapshot[group][0][field] = value
    response = await client.post(f"{PREFIX}/snapshots", json={"snapshot": snapshot}, headers=AUTH)
    assert response.status_code == 422
    assert await mongo_db[TELEMETRY_COLLECTION].count_documents({}) == 0


@pytest.mark.parametrize("taken_at", [float("nan"), float("inf"), -float("inf"), 1e30, -1e30, True, "today"])
async def test_invalid_timestamp_is_422_without_writes(client, mongo_db, taken_at):
    # Raw JSON also covers non-finite numbers accepted by the JSON decoder.
    response = await client.post(f"{PREFIX}/snapshots", content=json.dumps({"snapshot": _snapshot(taken_at)}),
                                 headers={**AUTH, "Content-Type": "application/json"})
    assert response.status_code == 422
    assert await mongo_db[TELEMETRY_COLLECTION].count_documents({}) == 0


async def test_trend_availability_and_forecast_read_back_ingested_data(client):
    now = time.time()
    for offset in (120, 60, 0):
        response = await client.post(f"{PREFIX}/snapshots", json={"snapshot": _snapshot(now - offset)}, headers=AUTH)
        assert response.status_code == 202
    trend = await client.get(f"{PREFIX}/devices/CAM-01/trend", params={"minutes": 10})
    assert trend.status_code == 200
    assert trend.json()["device_id"] == "CAM-01"
    assert len(trend.json()["points"]) == 3
    assert trend.json()["points"][-1]["bitrate_avg"] == pytest.approx(4000.0)
    sites = await client.get(f"{PREFIX}/sites/availability", params={"hours": 1})
    assert sites.status_code == 200
    assert sites.json()["sites"][0]["site"] == "s1"
    assert sites.json()["sites"][0]["availability"] == pytest.approx(1.0)
    forecast = await client.get(f"{PREFIX}/cabinets/CB-01/battery-forecast")
    assert forecast.status_code == 200
    assert forecast.json()["cabinet_id"] == "CB-01"
    assert forecast.json()["forecast"]["ups_battery_ratio"] == pytest.approx(1.0)
    assert forecast.json()["forecast"]["hours_to_empty"] is None


async def test_unknown_cabinet_forecast_is_404(client):
    assert (await client.get(f"{PREFIX}/cabinets/CB-404/battery-forecast")).status_code == 404


@pytest.mark.parametrize("method,path", [("get", "/sites/availability"), ("post", "/snapshots")])
async def test_disabled_module_hides_the_api(client, monkeypatch, method, path):
    monkeypatch.setattr(settings, "ITS_MODULE_ENABLED", False)
    response = await client.request(method, PREFIX + path, json={"snapshot": _snapshot(time.time())}, headers=AUTH)
    assert response.status_code == 404


@pytest.mark.parametrize("path,params", [
    ("/devices/CAM-01/trend", {"minutes": 100000}),
    ("/devices/CAM-01/trend", {"window_seconds": 9}),
    ("/sites/availability", {"hours": 169}),
    ("/cabinets/CB-01/battery-forecast", {"minutes": 4}),
    ("/cabinets/CB-01/battery-forecast", {"window_seconds": 21601}),
    ("/devices/bad$id/trend", {}),
])
async def test_query_bounds_are_validated(client, path, params):
    assert (await client.get(PREFIX + path, params=params)).status_code == 422


async def test_create_app_registers_router_and_closes_mongo(monkeypatch):
    from aiops_its.apps import api as app_api

    monkeypatch.setattr(settings, "ITS_MODULE_ENABLED", True)
    # The log-profile watcher would bind the process-wide Mongo client to this loop.
    monkeypatch.setattr(settings, "LOG_PROFILE_WATCH_ENABLED", False)
    close = AsyncMock()
    availability = AsyncMock(return_value=[])
    monkeypatch.setattr(app_api, "close_mongo_client", close)
    monkeypatch.setattr(telemetry_api.analytics, "site_availability", availability)
    app = app_api.create_app(session_factory=object())
    app.dependency_overrides[get_mongo_database] = lambda: object()
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as http:
            response = await http.get(f"{PREFIX}/sites/availability")
            assert response.status_code == 200
            assert response.json()["sites"] == []
        close.assert_not_awaited()
    availability.assert_awaited_once()
    close.assert_awaited_once()


async def test_lifespan_closes_mongo_when_relay_stop_fails(monkeypatch):
    from aiops_its.apps import api as app_api

    relay = AsyncMock()
    relay.stop.side_effect = RuntimeError("relay stop failed")
    close = AsyncMock()
    monkeypatch.setattr(app_api, "MongoLiveEventRelay", lambda *_args, **_kwargs: relay)
    monkeypatch.setattr(app_api, "close_mongo_client", close)
    app = app_api.create_app(db=object())
    with pytest.raises(RuntimeError, match="relay stop failed"):
        async with app.router.lifespan_context(app):
            pass
    relay.start.assert_awaited_once()
    close.assert_awaited_once()

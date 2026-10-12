# tests/unit/its/assets/test_api.py
from __future__ import annotations

from fastapi import FastAPI
import httpx
import pytest

from aiops_its.its.assets import api as geo_api
from aiops_its.its.assets.repository import AssetRepository
from aiops_its.its.assets.schema import assets_collection_spec
from aiops_its.its.topology import default_topology_path, load_topology
from aiops_its.platform_kernel.config import settings
from aiops_its.platform_kernel.mongo import get_mongo_database
from aiops_its.platform_kernel.mongo_schema import ensure_schema

BASE = "/api/v1/its/geo"


@pytest.fixture
async def client(mongo_db, monkeypatch):
    monkeypatch.setattr(settings, "ITS_MODULE_ENABLED", True)
    monkeypatch.setattr(settings, "ITS_INVENTORY_BACKEND", "yaml")
    await ensure_schema(mongo_db, (assets_collection_spec(),))
    await AssetRepository(mongo_db).replace_projection(load_topology(default_topology_path(), profile="small"), 0)
    app = FastAPI()
    app.include_router(geo_api.geo_router)
    app.dependency_overrides[get_mongo_database] = lambda: mongo_db
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as http:
        yield http


async def test_node_nearby_lists_other_devices_by_distance(client):
    response = await client.get(f"{BASE}/nodes/CAM-01/nearby", params={"radius_m": 300, "kind": "device"})
    assert response.status_code == 200
    body = response.json()
    assert body["node_id"] == "CAM-01" and body["radius_m"] == 300
    ids = [item["id"] for item in body["assets"]]
    assert {"CAM-02", "IOT-01"} <= set(ids) and "CAM-01" not in ids
    distances = [item["distance_m"] for item in body["assets"]]
    assert distances == sorted(distances)


async def test_node_nearby_filters_device_type(client):
    body = (await client.get(f"{BASE}/nodes/CAM-01/nearby", params={"radius_m": 300, "device_type": "camera"})).json()
    assert [item["id"] for item in body["assets"]] == ["CAM-02"]


async def test_point_nearby(client):
    body = (await client.get(f"{BASE}/nearby", params={"lat": 21.00262, "lon": 105.82088, "radius_m": 50})).json()
    assert body["assets"][0]["id"] == "CAM-01"
    assert body["assets"][0]["distance_m"] == pytest.approx(0, abs=0.5)


async def test_unknown_or_unlocated_node_is_404(client):
    assert (await client.get(f"{BASE}/nodes/NOPE/nearby")).status_code == 404
    response = await client.get(f"{BASE}/nodes/FIBER-NTS-01/nearby")
    assert response.status_code == 404
    assert "no location" in response.json()["detail"]


async def test_corridor_assets_follow_the_route(client):
    response = await client.get(f"{BASE}/corridors/truong-chinh-giai-phong/assets", params={"buffer_m": 150})
    assert response.status_code == 200
    body = response.json()
    sites = body["sites"]
    assert sites == ["nga-tu-so", "nga-tu-vong", "kim-lien"]
    ids = {item["id"] for item in body["assets"]}
    assert {"nga-tu-so", "nga-tu-vong", "kim-lien", "CAM-01", "CAM-03"} <= ids
    assert body["assets"][0]["id"] == "nga-tu-so"
    # Assets outside the corridor's sites sort last; within the corridor, site order is preserved.
    in_corridor = [item["site_id"] in sites for item in body["assets"]]
    assert in_corridor == sorted(in_corridor, reverse=True)
    indices = [sites.index(item["site_id"]) for item in body["assets"] if item["site_id"] in sites]
    assert indices == sorted(indices)
    devices = (
        await client.get(f"{BASE}/corridors/truong-chinh-giai-phong/assets", params={"buffer_m": 150, "kind": "device"})
    ).json()["assets"]
    assert devices and all(item["kind"] == "device" for item in devices)


async def test_unknown_corridor_is_404(client):
    assert (await client.get(f"{BASE}/corridors/nope/assets")).status_code == 404


async def test_bounds_are_validated(client):
    assert (await client.get(f"{BASE}/nodes/CAM-01/nearby", params={"radius_m": 999999})).status_code == 422
    assert (await client.get(f"{BASE}/nearby", params={"lat": 95, "lon": 105, "radius_m": 50})).status_code == 422


async def test_disabled_module_hides_geo(client, monkeypatch):
    monkeypatch.setattr(settings, "ITS_MODULE_ENABLED", False)
    assert (await client.get(f"{BASE}/nearby", params={"lat": 21, "lon": 105})).status_code == 404

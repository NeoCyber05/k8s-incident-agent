from __future__ import annotations

import asyncio

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
import yaml

import aiops_its.its.incident_views  # noqa: F401 - registers incident tables
from aiops_its.its.inventory import api as inventory_api
from aiops_its.its.inventory.models import ItsInventoryModel  # noqa: F401
from aiops_its.platform_kernel.config import settings
from aiops_its.platform_kernel.database import Base, get_db_session

TOKEN = "inventory-test-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "ITS_MODULE_ENABLED", True)
    monkeypatch.setattr(settings, "ITS_INVENTORY_ADMIN_TOKEN", TOKEN)
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'inventory.db'}")

    async def create() -> None:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)

    asyncio.run(create())
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async def session():
        async with factory() as db:
            yield db

    async def no_incidents(_db):
        return set()

    monkeypatch.setattr(inventory_api, "active_incident_nodes", no_incidents)
    app = FastAPI()
    app.include_router(inventory_api.inventory_router)
    app.dependency_overrides[get_db_session] = session
    yield TestClient(app)
    asyncio.run(engine.dispose())


def test_reads_need_no_token_and_filter_devices(client):
    devices = client.get("/api/v1/its/inventory/devices", params={"site": "nga-tu-so"}).json()
    assert {item["id"] for item in devices} == {"CAM-01", "CAM-02", "IOT-01"}
    cameras = client.get("/api/v1/its/inventory/devices", params={"type": "sensor"}).json()
    assert {item["id"] for item in cameras} == {
        "IOT-01", "IOT-02", "IOT-03", "IOT-04", "IOT-05", "IOT-06", "IOT-07",
    }
    assert client.get("/api/v1/its/inventory/devices/CAM-01").json()["switch_id"] == "SW-01"
    assert client.get("/api/v1/its/inventory/devices/NOPE").status_code == 404


def test_writes_require_token(client):
    body = {"type": "camera", "switch_id": "SW-01", "port": "8"}
    assert client.post("/api/v1/its/inventory/devices/CAM-80", json=body).status_code == 401
    bad = {"Authorization": "Bearer wrong"}
    assert client.post("/api/v1/its/inventory/devices/CAM-80", json=body, headers=bad).status_code == 401


def test_empty_admin_token_disables_writes(client, monkeypatch):
    monkeypatch.setattr(settings, "ITS_INVENTORY_ADMIN_TOKEN", "")
    response = client.post(
        "/api/v1/its/inventory/devices/CAM-80", json={"type": "camera", "switch_id": "SW-01", "port": "8"}, headers={"Authorization": "Bearer "}
    )
    assert response.status_code == 401


def test_create_update_delete_device_bumps_revision(client):
    created = client.post(
        "/api/v1/its/inventory/devices/CAM-80",
        json={"type": "camera", "switch_id": "SW-01", "port": 8, "attributes": {"baseline_bitrate_kbps": 2048}},
        headers=AUTH,
    )
    assert created.status_code == 201, created.text
    assert created.json()["revision"] == 1
    assert created.json()["item"]["attributes"] == {"baseline_bitrate_kbps": 2048}

    updated = client.put(
        "/api/v1/its/inventory/devices/CAM-80",
        json={"type": "camera", "switch_id": "SW-01", "port": "8", "model": "Axis"},
        headers=AUTH,
    )
    assert updated.status_code == 200
    assert updated.json()["revision"] == 2

    assert client.delete("/api/v1/its/inventory/devices/CAM-80", headers=AUTH).status_code == 200
    assert client.get("/api/v1/its/inventory/devices/CAM-80").status_code == 404


def test_conflicts_and_validation_errors(client):
    used_port = client.post(
        "/api/v1/its/inventory/devices/CAM-81", json={"type": "camera", "switch_id": "SW-01", "port": "1"}, headers=AUTH
    )
    assert used_port.status_code == 409
    assert used_port.json()["detail"]["dependents"] == ["CAM-01"]

    has_children = client.delete("/api/v1/its/inventory/switches/SW-01", headers=AUTH)
    assert has_children.status_code == 409

    bad_type = client.post(
        "/api/v1/its/inventory/devices/X-1", json={"type": "drone", "switch_id": "SW-01", "port": "7"}, headers=AUTH
    )
    assert bad_type.status_code == 422

    bad_body = client.post("/api/v1/its/inventory/devices/X-1", json={"switch_id": "SW-01"}, headers=AUTH)
    assert bad_body.status_code == 422


def test_delete_blocked_by_active_incident(client, monkeypatch):
    async def busy(_db):
        return {"CAM-01"}

    monkeypatch.setattr(inventory_api, "active_incident_nodes", busy)
    response = client.delete("/api/v1/its/inventory/devices/CAM-01", headers=AUTH)
    assert response.status_code == 409
    assert "incident" in response.json()["detail"]["message"]


def test_device_type_crud(client):
    custom_sign = {
        "label_vi": "Biển báo tùy chỉnh",
        "icon": "signpost",
        "poe_watts": 25,
        "allowed_actions": ["reboot_device"],
        "metrics": [{"key": "pixel_fault_pct", "label_vi": "Điểm ảnh lỗi", "unit": "%", "direction": "above", "warning": 5, "critical": 15}],
    }
    assert client.post("/api/v1/its/inventory/device-types/custom_sign", json=custom_sign, headers=AUTH).status_code == 201
    listed = {item["code"]: item for item in client.get("/api/v1/its/inventory/device-types").json()}
    assert listed["custom_sign"]["metrics"][0]["key"] == "pixel_fault_pct"
    assert listed["custom_sign"]["builtin"] is False
    assert listed["camera"]["builtin"] is True
    bad = {**custom_sign, "metrics": [{**custom_sign["metrics"][0], "warning": 50}]}
    assert client.put("/api/v1/its/inventory/device-types/custom_sign", json=bad, headers=AUTH).status_code == 422
    assert client.delete("/api/v1/its/inventory/device-types/camera", headers=AUTH).status_code == 409


def test_snapshot_returns_304_when_unchanged(client):
    first = client.get("/api/v1/its/inventory/snapshot")
    assert first.status_code == 200
    assert first.json()["revision"] == 0
    assert "CAM-01" in first.json()["document"]["devices"]
    assert client.get("/api/v1/its/inventory/snapshot", params={"since": 0}).status_code == 304


def test_export_then_import_merge_and_replace(client):
    exported = client.get("/api/v1/its/inventory/export")
    assert exported.headers["content-type"].startswith("application/yaml")
    document = yaml.safe_load(exported.text)
    assert "CAM-01" in document["devices"]

    patch = "devices:\n  CAM-01: {model: 'Axis Q1798'}\n"
    dry = client.post("/api/v1/its/inventory/import?mode=merge&dry_run=true", content=patch, headers=AUTH)
    assert dry.status_code == 200
    assert dry.json()["changes"]["devices"]["updated"] == ["CAM-01"]
    assert dry.json()["applied"] is False
    assert client.get("/api/v1/its/inventory/devices/CAM-01").json()["model"] != "Axis Q1798"

    applied = client.post("/api/v1/its/inventory/import?mode=merge", content=patch, headers=AUTH)
    assert applied.json()["applied"] is True
    assert client.get("/api/v1/its/inventory/devices/CAM-01").json()["model"] == "Axis Q1798"

    del document["devices"]["IOT-02"]
    switch = document["sites"]["nga-tu-vong"]["cabinets"]["CB-02"]["switches"]["SW-02"]
    switch["ports"] = {port: device for port, device in switch["ports"].items() if device != "IOT-02"}
    replaced = client.post(
        "/api/v1/its/inventory/import?mode=replace", content=yaml.safe_dump(document, allow_unicode=True), headers=AUTH
    )
    assert replaced.status_code == 200, replaced.text
    assert replaced.json()["changes"]["devices"]["deleted"] == ["IOT-02"]

    broken = client.post("/api/v1/its/inventory/import?mode=merge", content="devices: [", headers=AUTH)
    assert broken.status_code == 422


def test_module_disabled_hides_inventory(client, monkeypatch):
    monkeypatch.setattr(settings, "ITS_MODULE_ENABLED", False)
    assert client.get("/api/v1/its/inventory/devices").status_code == 404


def test_lab_inventory_imports_and_round_trips_real_collector_fields(client):
    from tests.unit.its.hybrid_doc import LAB_INVENTORY_PATH

    body = LAB_INVENTORY_PATH.read_bytes()
    url = "/api/v1/its/inventory/import"
    preview = client.post(url, params={"mode": "merge", "dry_run": "true"}, content=body, headers=AUTH)
    assert preview.status_code == 200
    assert set(preview.json()["changes"]["devices"]["created"]) == {"CAM-LAB-01", "CAM-LAB-02", "TSC-LAB-01"}
    assert client.post(url, params={"mode": "merge"}, content=body, headers=AUTH).json()["applied"] is True

    site = client.get("/api/v1/its/inventory/sites/lab-vdt").json()
    assert site["telemetry_source"] == "real"
    switch = client.get("/api/v1/its/inventory/switches/SW-LAB-01").json()
    assert (switch["probe_host"], switch["probe_port"]) == ("192.168.0.1", 80)
    camera = client.get("/api/v1/its/inventory/devices/CAM-LAB-01").json()
    assert camera["attributes"]["rtsp_credential_env"] == "LAB_CAM01_RTSP"

    # Editing the switch through the API keeps the probe target.
    updated = client.put(
        "/api/v1/its/inventory/switches/SW-LAB-01",
        json={"cabinet_id": "CB-LAB-01", "uplink_id": "UPL-LAB-01", "probe_host": "192.168.0.254", "probe_port": 443},
        headers=AUTH,
    )
    assert updated.status_code == 200
    exported = yaml.safe_load(client.get("/api/v1/its/inventory/export").text)
    lab = exported["sites"]["lab-vdt"]
    assert lab["telemetry_source"] == "real"
    assert lab["cabinets"]["CB-LAB-01"]["mqtt_node"] == "CB-LAB-01"
    switch_doc = lab["cabinets"]["CB-LAB-01"]["switches"]["SW-LAB-01"]
    assert (switch_doc["probe_host"], switch_doc["probe_port"]) == ("192.168.0.254", 443)
    assert switch_doc["ports"] == {"1": "CAM-LAB-01", "2": "CAM-LAB-02", "3": "TSC-LAB-01"}


def test_site_telemetry_source_is_validated(client):
    response = client.post(
        "/api/v1/its/inventory/sites/lab-x", json={"telemetry_source": "snmp"}, headers=AUTH
    )
    assert response.status_code == 422
    created = client.post("/api/v1/its/inventory/sites/lab-x", json={"telemetry_source": "real"}, headers=AUTH)
    assert created.status_code == 201
    assert created.json()["item"]["telemetry_source"] == "real"

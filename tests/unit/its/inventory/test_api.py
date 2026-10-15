from __future__ import annotations

import os
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from pydantic import ValidationError

import aiops_its.its.inventory.service as inventory_service
from aiops_its.its.topology import default_topology_path, load_topology
import yaml

from aiops_its import mongo_collections
from aiops_its.its.inventory import api as inventory_api
from aiops_its.its.inventory.service import InventoryConcurrencyError
from aiops_its.platform_kernel.config import settings
from aiops_its.platform_kernel.database import get_db_session
from aiops_its.platform_kernel.mongo import create_client, get_mongo_database
from tests.conftest import DEFAULT_TEST_URI

TOKEN = "inventory-test-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
def client(mongo_db, monkeypatch):
    monkeypatch.setattr(settings, "ITS_MODULE_ENABLED", True)
    # Assertions name devices of the compact seed; keep the city fleet directive out of it.
    compact_seed = inventory_service.seed_document
    monkeypatch.setattr(inventory_service, "seed_document", lambda **_: compact_seed(profile="small"))
    monkeypatch.setattr(settings, "ITS_INVENTORY_ADMIN_TOKEN", TOKEN)
    holder: dict[str, Any] = {}

    def database():
        # ``database`` is a sync dependency, so FastAPI calls it in a threadpool;
        # the first call actually happens right below, from the pytest thread,
        # to feed the bootstrap call. That is fine: AsyncMongoClient binds to an
        # event loop lazily on its first I/O, not at construction, and that
        # first I/O happens inside the TestClient portal loop (the bootstrap
        # call). mongo_db only supplies a throwaway database name and drops it
        # afterwards.
        if "client" not in holder:
            holder["client"] = create_client(os.getenv("MONGODB_TEST_URI", DEFAULT_TEST_URI))
        return holder["client"][mongo_db.name]

    async def no_incidents(_db):
        return set()

    monkeypatch.setattr(inventory_api, "active_incident_nodes", no_incidents)
    app = FastAPI()
    app.include_router(inventory_api.inventory_router)
    app.dependency_overrides[get_mongo_database] = database
    app.dependency_overrides[get_db_session] = lambda: None
    with TestClient(app) as http:
        try:
            http.portal.call(mongo_collections.bootstrap, database())
            yield http
        finally:
            http.portal.call(holder["client"].close)


def test_reads_need_no_token_and_filter_devices(client):
    seed = load_topology(default_topology_path(), profile="small").devices()
    devices = client.get("/api/v1/its/inventory/devices", params={"site": "nga-tu-so"}).json()
    assert {item["id"] for item in devices} == {node.id for node in seed if node.site_id == "nga-tu-so"}
    assert {"CAM-01", "CAM-02", "IOT-01"} <= {item["id"] for item in devices}
    sensors = client.get("/api/v1/its/inventory/devices", params={"type": "sensor"}).json()
    assert {item["id"] for item in sensors} == {node.id for node in seed if node.device_type == "sensor"}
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


def test_oversized_integer_value_returns_422(client):
    # BSON caps integers at 8 bytes; PostgreSQL's JSON column did not, so this
    # only surfaces now. InventoryService.apply must turn the BSON encoding
    # failure into a TopologyConfigurationError, which the API maps to 422.
    response = client.post(
        "/api/v1/its/inventory/devices/CAM-83",
        json={"type": "camera", "switch_id": "SW-01", "port": "9", "attributes": {"iccid": 2**70}},
        headers=AUTH,
    )
    assert response.status_code == 422


def test_concurrency_error_maps_to_409(client, monkeypatch):
    async def always_busy(self, change):
        raise InventoryConcurrencyError("inventory changed concurrently, retry")

    monkeypatch.setattr(inventory_api.InventoryService, "apply", always_busy)
    response = client.post(
        "/api/v1/its/inventory/devices/CAM-82", json={"type": "camera", "switch_id": "SW-01", "port": "2"}, headers=AUTH
    )
    assert response.status_code == 409
    assert response.json()["detail"]["message"] == "concurrent inventory write, retry"


def test_read_endpoints_do_not_open_a_postgres_session(client):
    def forbidden():
        raise AssertionError("read endpoint opened a PostgreSQL session")

    client.app.dependency_overrides[get_db_session] = forbidden
    assert client.get("/api/v1/its/inventory/snapshot").status_code == 200
    assert client.get("/api/v1/its/inventory/export").status_code == 200
    assert client.get("/api/v1/its/inventory/devices").status_code == 200
    assert client.get("/api/v1/its/inventory/devices/CAM-01").status_code == 200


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


def test_device_type_body_accepts_catalog_fields_and_rejects_unknown_values():
    body = inventory_api.DeviceTypeBody.model_validate(
        {"label_vi": "Biển VMS", "family": "vms", "switch_loss_effect": "unreachable"}
    )
    assert body.model_dump()["family"] == "vms"
    assert body.model_dump()["switch_loss_effect"] == "unreachable"
    with pytest.raises(ValidationError):
        inventory_api.DeviceTypeBody.model_validate({"label_vi": "X", "family": "traffic_light"})
    with pytest.raises(ValidationError):
        inventory_api.DeviceTypeBody.model_validate({"label_vi": "X", "switch_loss_effect": "degraded"})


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

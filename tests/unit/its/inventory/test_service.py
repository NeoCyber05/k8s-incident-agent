# tests/unit/its/inventory/test_service.py
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from aiops_its import mongo_collections
from aiops_its.its.assets.schema import ASSETS_COLLECTION
from aiops_its.its.catalog import TopologyConfigurationError
from aiops_its.its.inventory import service as service_module
from aiops_its.its.inventory.document import put_item
from aiops_its.its.inventory.service import InventoryConcurrencyError, InventoryService


@pytest.fixture
async def db(mongo_db):
    await mongo_collections.bootstrap(mongo_db)
    return mongo_db


def add_device(device_id: str, port: str, **extra):
    return lambda doc: put_item(
        doc, "devices", device_id, {"type": "camera", "switch_id": "SW-01", "port": port, **extra}, create=True
    )


async def test_empty_inventory_serves_yaml_seed_at_revision_zero(db):
    revision, document = await InventoryService(db).document()
    assert revision == 0
    assert "CAM-01" in document["devices"]
    assert "camera" in document["device_types"]


async def test_apply_persists_and_bumps_revision(db):
    revision, _ = await InventoryService(db).apply(add_device("CAM-99", "9"))
    assert revision == 1
    revision, _ = await InventoryService(db).apply(add_device("CAM-98", "8"))
    assert revision == 2
    service = InventoryService(db)
    assert await service.revision() == 2
    _, document = await service.document()
    assert {"CAM-98", "CAM-99"} <= set(document["devices"])


async def test_invalid_change_is_rejected_and_nothing_is_saved(db):
    def break_it(doc):
        doc = dict(doc)
        doc["devices"] = {**doc["devices"], "ORPHAN": {"type": "camera"}}
        return doc

    with pytest.raises(TopologyConfigurationError):
        await InventoryService(db).apply(break_it)
    assert await InventoryService(db).revision() == 0
    assert await db[ASSETS_COLLECTION].count_documents({}) == 0


async def test_apply_projects_assets_in_the_same_write(db):
    geo = {"geo": {"lat": 21.0031, "lon": 105.8202}}
    revision, _ = await InventoryService(db).apply(add_device("CAM-99", "9", **geo))
    asset = await db[ASSETS_COLLECTION].find_one({"_id": "CAM-99"})
    assert asset["location"] == {"type": "Point", "coordinates": [105.8202, 21.0031]}
    assert asset["revision"] == revision
    assert await db[ASSETS_COLLECTION].count_documents({"revision": {"$ne": revision}}) == 0


async def test_concurrent_writers_both_land_with_distinct_revisions(db):
    first, second = await asyncio.gather(
        InventoryService(db).apply(add_device("CAM-97", "7")),
        InventoryService(db).apply(add_device("CAM-96", "6")),
    )
    assert sorted([first[0], second[0]]) == [1, 2]
    _, document = await InventoryService(db).document()
    assert {"CAM-96", "CAM-97"} <= set(document["devices"])


async def test_ids_with_dots_round_trip(db):
    await InventoryService(db).apply(add_device("CAM.95", "5"))
    _, document = await InventoryService(db).document()
    assert "CAM.95" in document["devices"]


async def test_many_concurrent_writers_all_land_with_consecutive_revisions(db):
    writers = [InventoryService(db).apply(add_device(f"CAM-8{port}", str(port))) for port in range(4, 12)]
    results = await asyncio.gather(*writers)
    assert sorted(revision for revision, _ in results) == list(range(1, 9))
    revision, document = await InventoryService(db).document()
    assert revision == 8
    assert {f"CAM-8{port}" for port in range(4, 12)} <= set(document["devices"])


async def test_value_too_wide_for_bson_is_rejected_and_nothing_is_saved(db):
    with pytest.raises(TopologyConfigurationError):
        await InventoryService(db).apply(add_device("CAM-99", "9", attributes={"iccid": 2**70}))
    assert await InventoryService(db).revision() == 0


async def test_gives_up_after_max_attempts_when_revision_keeps_moving(db, monkeypatch):
    await InventoryService(db).apply(add_device("CAM-99", "9"))

    class StaleReader(InventoryService):
        async def document(self):
            revision, document = await super().document()
            return revision - 1, document

    sleeps: list[float] = []

    async def no_sleep(delay):
        sleeps.append(delay)

    # Replace only the service module's ``asyncio`` name: patching asyncio.sleep globally turns
    # PyMongo's background polling loops into busy loops that never yield, hanging the event loop.
    monkeypatch.setattr(service_module, "asyncio", SimpleNamespace(sleep=no_sleep))
    calls = 0

    def change(doc):
        nonlocal calls
        calls += 1
        return put_item(doc, "devices", "CAM-98", {"type": "camera", "switch_id": "SW-01", "port": "8"}, create=True)

    with pytest.raises(InventoryConcurrencyError):
        await StaleReader(db).apply(change)
    assert calls == service_module.MAX_APPLY_ATTEMPTS
    assert len(sleeps) == service_module.MAX_APPLY_ATTEMPTS - 1
    assert all(0 <= delay <= 0.5 for delay in sleeps)
    assert await InventoryService(db).revision() == 1

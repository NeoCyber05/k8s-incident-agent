from __future__ import annotations

import pytest

from aiops_its import mongo_collections
from aiops_its.its.assets.schema import ASSETS_COLLECTION
from aiops_its.its.inventory.bootstrap import bootstrap_inventory
from aiops_its.its.inventory.document import put_item
from aiops_its.its.inventory.service import InventoryService
from aiops_its.its.topology import default_topology_path, load_topology


@pytest.fixture
async def db(mongo_db):
    await mongo_collections.bootstrap(mongo_db)
    return mongo_db


def node_count() -> int:
    return len(load_topology(default_topology_path()).nodes())


async def test_yaml_backend_projects_the_yaml_topology(db):
    assert await bootstrap_inventory(db, backend="yaml") == "yaml-projected"
    assert await db[ASSETS_COLLECTION].count_documents({"revision": 0}) == node_count()
    assert await InventoryService(db).revision() == 0


async def test_empty_inventory_projects_the_seed_without_writing_it(db):
    assert await bootstrap_inventory(db, backend="db") == "seed-projected"
    assert await InventoryService(db).revision() == 0
    assert await db[ASSETS_COLLECTION].count_documents({}) == node_count()


async def test_existing_mongo_inventory_repairs_a_stale_projection(db):
    revision, _ = await InventoryService(db).apply(
        lambda doc: put_item(doc, "devices", "CAM-76", {"type": "camera", "switch_id": "SW-01", "port": "6"}, create=True)
    )
    await db[ASSETS_COLLECTION].delete_many({})
    assert await bootstrap_inventory(db, backend="db") == "projected-mongo"
    asset = await db[ASSETS_COLLECTION].find_one({"_id": "CAM-76"})
    assert asset is not None and asset["revision"] == revision


async def test_rerun_is_idempotent(db):
    await bootstrap_inventory(db, backend="db")
    await bootstrap_inventory(db, backend="db")
    assert await db[ASSETS_COLLECTION].count_documents({}) == node_count()

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from pymongo.errors import WriteError

from aiops_its import mongo_collections
from aiops_its.its.assets.documents import asset_documents
from aiops_its.its.assets.schema import ASSETS_COLLECTION
from aiops_its.its.inventory.schema import INVENTORY_COLLECTION
from aiops_its.its.telemetry.documents import TELEMETRY_COLLECTION
from aiops_its.its.topology import default_topology_path, load_topology
from aiops_its.platform_kernel.config import settings


def test_collection_names_are_unique():
    names = [spec.name for spec in mongo_collections.all_collection_specs()]
    assert len(names) == len(set(names))
    assert TELEMETRY_COLLECTION in names


def test_telemetry_ttl_follows_settings(monkeypatch):
    monkeypatch.setattr(settings, "ITS_TELEMETRY_TTL_SECONDS", 7200)
    spec = {s.name: s for s in mongo_collections.all_collection_specs()}[TELEMETRY_COLLECTION]
    assert spec.expire_after_seconds == 7200
    assert spec.timeseries is not None and spec.timeseries.meta_field == "meta"


async def test_bootstrap_creates_every_collection(mongo_db):
    await mongo_collections.bootstrap(mongo_db)
    names = set(await mongo_db.list_collection_names())
    assert {spec.name for spec in mongo_collections.all_collection_specs()} <= names
    indexes = await mongo_db[TELEMETRY_COLLECTION].index_information()
    assert {"node_ts", "kind_site_ts"} <= set(indexes)


async def test_bootstrap_creates_inventory_and_assets_collections(mongo_db):
    await mongo_collections.bootstrap(mongo_db)
    names = set(await mongo_db.list_collection_names())
    assert {INVENTORY_COLLECTION, ASSETS_COLLECTION} <= names
    indexes = await mongo_db[ASSETS_COLLECTION].index_information()
    assert indexes["location_kind"]["key"] == [("location", "2dsphere"), ("kind", 1)]
    assert indexes["kind_site"]["key"] == [("kind", 1), ("site_id", 1)]


async def test_inventory_validator_rejects_a_document_without_revision(mongo_db):
    await mongo_collections.bootstrap(mongo_db)
    with pytest.raises(WriteError):
        await mongo_db[INVENTORY_COLLECTION].insert_one({"_id": "current", "document": {}})


async def test_assets_validator_rejects_an_unknown_kind(mongo_db):
    await mongo_collections.bootstrap(mongo_db)
    with pytest.raises(WriteError):
        await mongo_db[ASSETS_COLLECTION].insert_one({"_id": "X", "kind": "drone", "site_id": "s", "revision": 1})


async def test_assets_validator_accepts_every_node_of_the_default_topology(mongo_db):
    await mongo_collections.bootstrap(mongo_db)
    docs = asset_documents(load_topology(default_topology_path()), 0)
    await mongo_db[ASSETS_COLLECTION].insert_many(docs)
    assert await mongo_db[ASSETS_COLLECTION].count_documents({}) == len(docs)


async def test_inventory_validator_accepts_a_well_formed_document(mongo_db):
    await mongo_collections.bootstrap(mongo_db)
    await mongo_db[INVENTORY_COLLECTION].insert_one(
        {"_id": "current", "revision": 1, "document": {"sites": {}}, "updated_at": datetime.now(timezone.utc)}
    )


async def test_assets_validator_rejects_a_location_with_one_coordinate(mongo_db):
    await mongo_collections.bootstrap(mongo_db)
    with pytest.raises(WriteError):
        await mongo_db[ASSETS_COLLECTION].insert_one(
            {
                "_id": "X",
                "kind": "device",
                "site_id": "s",
                "revision": 1,
                "location": {"type": "Point", "coordinates": [105.8]},
            }
        )

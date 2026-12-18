from __future__ import annotations

from k8s_incident_agent import mongo_collections


def test_collection_names_are_unique():
    names = [spec.name for spec in mongo_collections.all_collection_specs()]
    assert len(names) == len(set(names))
    assert "incidents" in names


async def test_bootstrap_creates_every_collection(mongo_db):
    await mongo_collections.bootstrap(mongo_db)
    names = set(await mongo_db.list_collection_names())
    assert {spec.name for spec in mongo_collections.all_collection_specs()} <= names

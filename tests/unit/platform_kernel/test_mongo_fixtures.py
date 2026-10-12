from __future__ import annotations

import pytest


async def test_mongo_db_is_an_empty_throwaway_database(mongo_db, mongo_client):
    assert mongo_db.name.startswith("aiops_test_")
    assert await mongo_db.list_collection_names() == []
    await mongo_db["probe"].insert_one({"x": 1})
    assert mongo_db.name in await mongo_client.list_database_names()


async def test_assert_uses_index_accepts_index_scan_and_rejects_collection_scan(
    mongo_db, assert_uses_index
):
    collection = mongo_db["probe"]
    await collection.insert_many([{"k": i, "v": i % 3} for i in range(20)])
    await collection.create_index([("k", 1)], name="k")
    await assert_uses_index(collection, filter={"k": 5})
    await assert_uses_index(
        collection,
        pipeline=[
            {"$match": {"k": {"$gte": 3}}},
            {"$project": {"_id": 0, "k": 1, "v": 1}},
        ],
    )
    with pytest.raises(AssertionError):
        await assert_uses_index(collection, filter={"v": 1})


def test_tests_without_mongo_fixtures_are_not_marked(request):
    assert request.node.get_closest_marker("mongo") is None

from __future__ import annotations

import json

import pytest

from aiops_its.its.assets.geometry import corridor_area
from aiops_its.its.assets.repository import AssetRepository, along_filter, nearby_pipeline
from aiops_its.its.assets.schema import ASSETS_COLLECTION, assets_collection_spec
from aiops_its.its.inventory.document import delete_item
from aiops_its.its.inventory.service import seed_document
from aiops_its.its.topology import default_topology_path, load_topology, parse_topology
from aiops_its.platform_kernel.mongo_schema import ensure_schema

CAM_01 = (105.82088, 21.00262)
NGA_TU_SO = (105.8200, 21.0030)
NGA_TU_VONG = (105.8410, 20.9965)


@pytest.fixture
async def assets(mongo_db):
    await ensure_schema(mongo_db, (assets_collection_spec(),))
    repository = AssetRepository(mongo_db)
    await repository.replace_projection(load_topology(default_topology_path(), profile="small"), 3)
    return repository


async def test_projection_is_replaced_not_accumulated(assets, mongo_db):
    topology = load_topology(default_topology_path(), profile="small")
    collection = mongo_db[ASSETS_COLLECTION]
    assert await collection.count_documents({}) == len(topology.nodes())

    smaller = parse_topology(delete_item(seed_document(profile="small"), "devices", "CAM-02"))
    await assets.replace_projection(smaller, 4)
    assert await collection.count_documents({}) == len(topology.nodes()) - 1
    assert await collection.find_one({"_id": "CAM-02"}) is None
    assert {doc["revision"] async for doc in collection.find({}, {"revision": 1})} == {4}


async def test_nearby_returns_closest_devices_first_with_distance(assets):
    found = await assets.nearby(*CAM_01, radius_m=300, kinds=("device",), exclude=("CAM-01",))
    ids = [item["id"] for item in found]
    assert {"CAM-02", "IOT-01"} <= set(ids)
    assert "CAM-01" not in ids
    distances = [item["distance_m"] for item in found]
    assert distances == sorted(distances)
    cam02 = next(item for item in found if item["id"] == "CAM-02")
    assert cam02["distance_m"] == pytest.approx(120.2, abs=1.0)
    assert (cam02["lon"], cam02["lat"]) == (105.82066, 21.00368)
    assert all(item["kind"] == "device" for item in found)


async def test_nearby_respects_radius_and_device_type(assets):
    assert await assets.nearby(*CAM_01, radius_m=100, kinds=("device",), exclude=("CAM-01",)) == []
    cameras = await assets.nearby(*CAM_01, radius_m=300, device_types=("camera",), exclude=("CAM-01",))
    assert [item["id"] for item in cameras] == ["CAM-02"]


async def test_nearby_respects_limit(assets):
    everything = await assets.nearby(*CAM_01, radius_m=300, kinds=("device",), exclude=("CAM-01",))
    found = await assets.nearby(*CAM_01, radius_m=300, kinds=("device",), exclude=("CAM-01",), limit=1)
    assert len(everything) > 1
    assert [item["id"] for item in found] == [everything[0]["id"]]


async def test_location_of_node(assets):
    assert await assets.location_of("CAM-01") == CAM_01
    assert await assets.location_of("FIBER-NTS-01") is None  # uplinks have no coordinates
    assert await assets.location_of("NOPE") is None


async def test_along_finds_assets_inside_the_corridor_buffer(assets, mongo_db):
    collection = mongo_db[ASSETS_COLLECTION]
    mid = ((NGA_TU_SO[0] + NGA_TU_VONG[0]) / 2, (NGA_TU_SO[1] + NGA_TU_VONG[1]) / 2)
    north_m = 1 / 111_320  # one metre of latitude in degrees
    await collection.insert_many(
        [
            {"_id": "PROBE-ON", "kind": "device", "site_id": "x", "revision": 3,
             "location": {"type": "Point", "coordinates": [mid[0], mid[1]]}},
            {"_id": "PROBE-NEAR", "kind": "device", "site_id": "x", "revision": 3,
             "location": {"type": "Point", "coordinates": [mid[0], mid[1] + 50 * north_m]}},
            {"_id": "PROBE-FAR", "kind": "device", "site_id": "x", "revision": 3,
             "location": {"type": "Point", "coordinates": [mid[0], mid[1] + 400 * north_m]}},
        ]
    )
    results = await assets.along(corridor_area([NGA_TU_SO, NGA_TU_VONG], 150), kinds=("device",))
    by_id = {item["id"]: item for item in results}
    found = set(by_id)
    assert {"PROBE-ON", "PROBE-NEAR", "CAM-01", "CAM-03"} <= found
    assert "PROBE-FAR" not in found
    assert "CB-01" not in found  # kind filter
    probe_on = by_id["PROBE-ON"]
    assert (probe_on["lon"], probe_on["lat"]) == (mid[0], mid[1])


async def test_along_with_no_area_returns_empty(assets):
    assert await assets.along([], kinds=("device",)) == []


async def test_replace_projection_with_empty_topology_clears_the_collection(assets, mongo_db):
    collection = mongo_db[ASSETS_COLLECTION]
    empty = parse_topology({"sites": {"x": {}}, "devices": {}})
    await assets.replace_projection(empty, 5)
    assert await collection.count_documents({}) == 1
    assert await collection.find_one({"_id": "x"}) is not None


async def test_geo_queries_use_the_2dsphere_index(assets, mongo_db, assert_uses_index):
    collection = mongo_db[ASSETS_COLLECTION]
    # $geoNear fails outright without a 2dsphere index; its winning plan is GEO_NEAR_2DSPHERE, not IXSCAN.
    pipeline = nearby_pipeline(*CAM_01, radius_m=300, kinds=("device",), device_types=(), exclude=(), limit=5)
    plan = await mongo_db.command("explain", {"aggregate": ASSETS_COLLECTION, "pipeline": pipeline, "cursor": {}})
    assert "GEO_NEAR_2DSPHERE" in json.dumps(plan, default=str)

    corridor = along_filter(corridor_area([NGA_TU_SO, NGA_TU_VONG], 150), kinds=())
    await assert_uses_index(collection, filter=corridor)
    explained = await collection.find(corridor).explain()
    assert "location_kind" in json.dumps(explained["queryPlanner"]["winningPlan"], default=str)

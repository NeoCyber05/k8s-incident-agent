# tests/unit/its/assets/test_documents.py
from __future__ import annotations

from aiops_its.its.assets.documents import asset_documents
from aiops_its.its.topology import default_topology_path, load_topology


def _by_id():
    topology = load_topology(default_topology_path())
    return topology, {doc["_id"]: doc for doc in asset_documents(topology, 7)}


def test_one_document_per_topology_node():
    topology, docs = _by_id()
    assert set(docs) == {node.id for node in topology.nodes()}
    assert all(doc["revision"] == 7 for doc in docs.values())


def test_device_location_is_a_geojson_point_in_lon_lat_order():
    _, docs = _by_id()
    cam = docs["CAM-01"]
    assert cam["location"] == {"type": "Point", "coordinates": [105.82088, 21.00262]}
    assert cam["kind"] == "device"
    assert cam["site_id"] == "nga-tu-so"
    assert cam["device_type"] == "camera"
    assert cam["parents"] == ["SW-01"]


def test_nodes_without_geo_have_no_location_field():
    _, docs = _by_id()
    uplink = docs["FIBER-NTS-01"]
    assert uplink["kind"] == "uplink"
    assert "location" not in uplink


def test_switch_sits_at_its_cabinet():
    _, docs = _by_id()
    assert docs["SW-01"]["location"] == docs["CB-01"]["location"]

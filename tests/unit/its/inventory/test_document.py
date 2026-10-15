from __future__ import annotations

import pytest

from aiops_its.its.catalog import TopologyConfigurationError
from aiops_its.its.inventory.document import (
    InventoryConflictError,
    InventoryNotFoundError,
    delete_item,
    diff_documents,
    get_item,
    list_items,
    merge_documents,
    normalize,
    put_item,
)
from aiops_its.its.topology import parse_topology


def base() -> dict:
    return normalize(
        {
            "sites": {
                "s1": {
                    "display_name": "Site 1",
                    "geo": {"lat": 21.0, "lon": 105.8},
                    "uplinks": {"UP-1": {"kind": "fiber"}},
                    "cabinets": {
                        "CB-1": {
                            "power_feed": "EVN-1",
                            "switches": {"SW-1": {"uplink": "UP-1", "ports": {1: "CAM-1", 2: "IOT-1"}}},
                        }
                    },
                }
            },
            "devices": {
                "CAM-1": {"type": "camera", "model": "Hik", "baseline_bitrate_kbps": 4096},
                "IOT-1": {"type": "sensor"},
            },
        }
    )


def test_normalize_adds_default_catalog_and_string_ports():
    doc = base()
    assert set(doc["device_types"]) == {"camera", "sensor", "controller"}
    assert doc["sites"]["s1"]["cabinets"]["CB-1"]["switches"]["SW-1"]["ports"] == {"1": "CAM-1", "2": "IOT-1"}


def test_list_items_flattens_each_kind():
    doc = base()
    assert list_items(doc, "sites") == [{"id": "s1", "display_name": "Site 1", "geo": {"lat": 21.0, "lon": 105.8}}]
    assert list_items(doc, "uplinks") == [{"id": "UP-1", "site_id": "s1", "kind": "fiber"}]
    assert list_items(doc, "cabinets") == [{"id": "CB-1", "site_id": "s1", "power_feed": "EVN-1"}]
    assert list_items(doc, "switches") == [{"id": "SW-1", "site_id": "s1", "cabinet_id": "CB-1", "uplink_id": "UP-1"}]
    camera = get_item(doc, "devices", "CAM-1")
    assert camera == {
        "id": "CAM-1",
        "site_id": "s1",
        "switch_id": "SW-1",
        "port": "1",
        "type": "camera",
        "model": "Hik",
        "attributes": {"baseline_bitrate_kbps": 4096},
    }
    assert [item["code"] for item in list_items(doc, "device-types")] == ["camera", "controller", "sensor"]


def test_get_unknown_item_raises_not_found():
    with pytest.raises(InventoryNotFoundError):
        get_item(base(), "devices", "CAM-404")


def test_create_device_on_free_port():
    doc = put_item(base(), "devices", "CAM-2", {"type": "camera", "switch_id": "SW-1", "port": 3}, create=True)
    assert doc["sites"]["s1"]["cabinets"]["CB-1"]["switches"]["SW-1"]["ports"]["3"] == "CAM-2"
    assert parse_topology(doc).node("CAM-2").parents == ("SW-1",)


def test_create_device_on_used_port_conflicts():
    with pytest.raises(InventoryConflictError) as raised:
        put_item(base(), "devices", "CAM-2", {"type": "camera", "switch_id": "SW-1", "port": "1"}, create=True)
    assert raised.value.dependents == ("CAM-1",)


def test_create_existing_id_conflicts_and_update_missing_is_not_found():
    with pytest.raises(InventoryConflictError):
        put_item(base(), "devices", "CAM-1", {"type": "camera", "switch_id": "SW-1", "port": "9"}, create=True)
    with pytest.raises(InventoryNotFoundError):
        put_item(base(), "devices", "CAM-9", {"type": "camera", "switch_id": "SW-1", "port": "9"}, create=False)


def test_move_device_to_another_port_frees_the_old_one():
    doc = put_item(
        base(), "devices", "CAM-1", {"type": "camera", "switch_id": "SW-1", "port": "5", "model": "Dahua"}, create=False
    )
    ports = doc["sites"]["s1"]["cabinets"]["CB-1"]["switches"]["SW-1"]["ports"]
    assert ports == {"2": "IOT-1", "5": "CAM-1"}
    assert doc["devices"]["CAM-1"] == {"type": "camera", "model": "Dahua"}


def test_device_with_unknown_type_is_invalid():
    with pytest.raises(TopologyConfigurationError, match="type must be one of"):
        put_item(base(), "devices", "X-1", {"type": "drone", "switch_id": "SW-1", "port": "7"}, create=True)


def test_update_site_keeps_children():
    doc = put_item(base(), "sites", "s1", {"display_name": "Renamed"}, create=False)
    assert doc["sites"]["s1"]["display_name"] == "Renamed"
    assert "CB-1" in doc["sites"]["s1"]["cabinets"]


def test_create_site_cabinet_switch_chain():
    doc = put_item(base(), "sites", "s2", {"display_name": "Site 2"}, create=True)
    doc = put_item(doc, "uplinks", "UP-2", {"site_id": "s2", "kind": "lte"}, create=True)
    doc = put_item(doc, "cabinets", "CB-2", {"site_id": "s2"}, create=True)
    doc = put_item(doc, "switches", "SW-2", {"cabinet_id": "CB-2", "uplink_id": "UP-2"}, create=True)
    topology = parse_topology(doc)
    assert topology.node("SW-2").parents == ("CB-2", "UP-2")


def test_switch_with_uplink_from_another_site_is_invalid():
    doc = put_item(base(), "sites", "s2", {}, create=True)
    doc = put_item(doc, "cabinets", "CB-2", {"site_id": "s2"}, create=True)
    with pytest.raises(TopologyConfigurationError, match="not declared"):
        put_item(doc, "switches", "SW-2", {"cabinet_id": "CB-2", "uplink_id": "UP-1"}, create=True)


def test_update_switch_keeps_its_ports():
    doc = put_item(base(), "switches", "SW-1", {"cabinet_id": "CB-1"}, create=False)
    switch = doc["sites"]["s1"]["cabinets"]["CB-1"]["switches"]["SW-1"]
    assert switch == {"ports": {"1": "CAM-1", "2": "IOT-1"}}


def test_builtin_type_only_accepts_label_and_icon_changes():
    current = base()["device_types"]["camera"]
    doc = put_item(
        base(),
        "device-types",
        "camera",
        {
            "label_vi": "Camera CCTV", "icon": "scan-line", "poe_watts": 50, "allowed_actions": [],
            "metrics": [], "family": "generic", "switch_loss_effect": "unreachable",
        },
        create=False,
    )
    camera = doc["device_types"]["camera"]
    assert camera["label_vi"] == "Camera CCTV"
    assert camera["icon"] == "scan-line"
    assert camera["poe_watts"] == 9.5
    assert camera["allowed_actions"] == ["reboot_device", "reset_poe_port"]
    assert camera.get("family") == current.get("family")
    assert camera.get("switch_loss_effect") == current.get("switch_loss_effect")


@pytest.mark.parametrize("optional_fields", [{}, {"family": None, "switch_loss_effect": None}])
def test_device_type_update_keeps_family_and_effect_when_omitted_or_null(optional_fields):
    doc = put_item(
        base(),
        "device-types",
        "vms",
        {"label_vi": "VMS", "icon": "signpost", "family": "vms", "switch_loss_effect": "unreachable"},
        create=True,
    )
    doc = put_item(
        doc,
        "device-types",
        "vms",
        {"label_vi": "Biển VMS", "icon": "signpost", **optional_fields},
        create=False,
    )
    stored = doc["device_types"]["vms"]
    assert stored["label_vi"] == "Biển VMS"
    assert stored["family"] == "vms"
    assert stored["switch_loss_effect"] == "unreachable"


@pytest.mark.parametrize(
    ("kind", "item_id", "dependents"),
    [
        ("sites", "s1", ("CB-1", "UP-1")),
        ("uplinks", "UP-1", ("SW-1",)),
        ("cabinets", "CB-1", ("SW-1",)),
        ("switches", "SW-1", ("CAM-1", "IOT-1")),
        ("device-types", "sensor", ("IOT-1",)),
        ("device-types", "camera", ()),
    ],
)
def test_delete_with_dependents_conflicts(kind, item_id, dependents):
    with pytest.raises(InventoryConflictError) as raised:
        delete_item(base(), kind, item_id)
    assert raised.value.dependents == dependents


def test_delete_device_frees_port():
    doc = delete_item(base(), "devices", "IOT-1")
    assert "IOT-1" not in doc["devices"]
    assert doc["sites"]["s1"]["cabinets"]["CB-1"]["switches"]["SW-1"]["ports"] == {"1": "CAM-1"}


def test_merge_upserts_nested_without_dropping_existing():
    incoming = {
        "sites": {"s1": {"cabinets": {"CB-1": {"switches": {"SW-1": {"ports": {3: "CAM-3"}}}}}}},
        "devices": {"CAM-3": {"type": "camera"}, "CAM-1": {"model": "New"}},
    }
    merged = merge_documents(base(), incoming)
    assert merged["sites"]["s1"]["cabinets"]["CB-1"]["switches"]["SW-1"]["ports"] == {"1": "CAM-1", "2": "IOT-1", "3": "CAM-3"}
    assert merged["devices"]["CAM-1"] == {"type": "camera", "model": "New", "baseline_bitrate_kbps": 4096}
    parse_topology(merged)


def test_diff_reports_created_updated_deleted_per_kind():
    old = base()
    new = put_item(old, "devices", "CAM-2", {"type": "camera", "switch_id": "SW-1", "port": "3"}, create=True)
    new = put_item(new, "devices", "CAM-1", {"type": "camera", "switch_id": "SW-1", "port": "1", "model": "X"}, create=False)
    new = delete_item(new, "devices", "IOT-1")
    changes = diff_documents(old, new)
    assert changes["devices"] == {"created": ["CAM-2"], "updated": ["CAM-1"], "deleted": ["IOT-1"]}
    assert changes["sites"] == {"created": [], "updated": [], "deleted": []}

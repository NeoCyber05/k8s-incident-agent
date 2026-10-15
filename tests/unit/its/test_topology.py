from __future__ import annotations

import copy

import pytest

from aiops_its.its.topology import (
    TopologyConfigurationError,
    load_topology,
    parse_topology,
)
from aiops_its.its.topology import default_topology_path


BASE = {
    "sites": {
        "s1": {
            "display_name": "Site 1",
            "geo": {"lat": 21.0, "lon": 105.8},
            "uplinks": {"UP-1": {"kind": "fiber"}},
            "cabinets": {
                "CB-1": {
                    "geo": {"lat": 21.001, "lon": 105.801},
                    "switches": {"SW-1": {"uplink": "UP-1", "ports": {1: "CAM-1", 2: "CAM-2", 3: "IOT-1"}}},
                }
            },
        },
        "s2": {
            "cabinets": {"CB-2": {"switches": {"SW-2": {"ports": {1: "CAM-3"}}}}},
        },
    },
    "devices": {
        "CAM-1": {"type": "camera", "heading": "North", "geo": {"lat": 21.002, "lon": 105.802}},
        "CAM-2": {"type": "camera", "geo": {"lat": 20.999, "lon": 105.799}},
        "IOT-1": {"type": "sensor"},
        "CAM-3": {"type": "camera"},
    },
}


@pytest.fixture
def topology():
    return parse_topology(copy.deepcopy(BASE))


def test_repository_topology_file_is_valid():
    topology = load_topology(default_topology_path())
    assert {node.id for node in topology.devices()} >= {"CAM-01", "CAM-02", "IOT-01"}
    assert topology.cabinet_of("CAM-01") == "CB-01"
    assert topology.site_of("CAM-01") == "nga-tu-so"


def test_repository_catalog_declares_device_families():
    types = load_topology(default_topology_path()).device_types
    assert {code for code, spec in types.items() if spec.family == "ip_camera"} == {
        "camera",
        "traffic_camera",
        "anpr_camera",
    }
    assert types["controller"].family == "signal_controller"
    assert types["controller"].switch_loss_effect == "unreachable"
    assert types["vms"].family == "vms"
    assert types["vms"].switch_loss_effect == "unreachable"
    assert types["water_level"].family == "sensor"


def test_ancestors_are_nearest_first_and_include_power_and_network_paths(topology):
    assert topology.ancestors("CAM-1") == ["SW-1", "CB-1", "UP-1", "s1"]
    assert topology.is_ancestor("CB-1", "CAM-1")
    assert topology.is_ancestor("UP-1", "CAM-1")
    assert not topology.is_ancestor("CAM-2", "CAM-1")
    assert not topology.is_ancestor("CB-2", "CAM-1")


def test_immutable_ancestor_lookup_reuses_walk_without_exposing_cached_list(topology, monkeypatch):
    from unittest.mock import Mock

    walk = Mock(wraps=topology._walk)
    monkeypatch.setattr(topology, '_walk', walk)
    upstream = topology.ancestors('CAM-1')
    assert upstream == ['SW-1', 'CB-1', 'UP-1', 's1']
    upstream.clear()
    assert topology.ancestors('CAM-1') == ['SW-1', 'CB-1', 'UP-1', 's1']
    assert topology.cabinet_of('CAM-1') == 'CB-1'
    assert walk.call_count == 1


def test_replacement_topology_has_independent_ancestry_and_simulator_samples():
    from aiops_its.its.simulator.engine import FieldSimulator

    original = parse_topology(copy.deepcopy(BASE))
    assert original.ancestors('CAM-1') == ['SW-1', 'CB-1', 'UP-1', 's1']
    assert original.cabinet_of('CAM-1') == 'CB-1'
    edited = copy.deepcopy(BASE)
    edited['sites']['s1']['cabinets']['CB-1']['switches']['SW-1']['ports'].pop(1)
    edited['sites']['s2']['cabinets']['CB-2']['switches']['SW-2']['ports'][2] = 'CAM-1'
    replacement = parse_topology(edited)
    assert replacement.ancestors('CAM-1') == ['SW-2', 'CB-2', 's2']
    assert replacement.cabinet_of('CAM-1') == 'CB-2'
    assert replacement.is_ancestor('CB-2', 'CAM-1')
    assert not replacement.is_ancestor('CB-1', 'CAM-1')
    assert original.cabinet_of('CAM-1') == 'CB-1'
    simulator = FieldSimulator(original, seed=23)
    simulator.set_topology(replacement)
    simulator.grid_off('CB-1', ups_remaining_ratio=0)
    assert simulator.device_up('CAM-1')
    simulator.grid_off('CB-2', ups_remaining_ratio=0)
    assert not simulator.device_up('CAM-1')


def test_cached_graph_matches_uncached_seeded_snapshots_and_exported_samples():
    from aiops_its.its.collector.exporter import FieldMetricsCollector
    from aiops_its.its.simulator.engine import FieldSimulator
    from aiops_its.its.topology import Topology
    from aiops_its.benchmarks.its.series import collect_samples

    class UncachedTopology(Topology):
        def ancestors(self, node_id):
            return self._walk(node_id, self.parents)

        def cabinet_of(self, node_id):
            node = self.node(node_id)
            if node.kind == 'cabinet':
                return node.id
            return next((ancestor for ancestor in self.ancestors(node_id)
                         if self.node(ancestor).kind == 'cabinet'), None)

    cached = parse_topology(copy.deepcopy(BASE))
    reference = UncachedTopology({node.id: node for node in cached.nodes()}, cached.device_types)
    simulators = [FieldSimulator(graph, seed=23) for graph in (cached, reference)]
    collectors = [FieldMetricsCollector(graph, 'simulator') for graph in (cached, reference)]
    for index in range(12):
        for simulator in simulators:
            if index == 2:
                simulator.device_fail('CAM-1', mode='poe_hang')
            if index == 4:
                simulator.reset_poe_port('CAM-1')
            if index == 7:
                simulator.grid_off('CB-2', ups_remaining_ratio=0)
            simulator.advance(5)
        snapshots = [simulator.snapshot(now=simulator.sim_seconds) for simulator in simulators]
        assert snapshots[0] == snapshots[1]
        for collector, snapshot in zip(collectors, snapshots):
            collector.update(snapshot)
        assert collect_samples(collectors[0]) == collect_samples(collectors[1])


def test_depth_orders_upstream_nodes_first(topology):
    assert topology.depth("s1") == 0
    assert topology.depth("CB-1") == 1
    assert topology.depth("SW-1") == 2
    assert topology.depth("CAM-1") == 3


def test_blast_radius_of_cabinet_covers_switch_and_devices_only_in_that_cabinet(topology):
    radius = topology.blast_radius("CB-1")
    assert radius.devices == ("CAM-1", "CAM-2", "IOT-1")
    assert radius.switches == ("SW-1",)
    assert radius.cabinets == ("CB-1",)
    assert radius.sites == ("s1",)
    assert radius.geo_bbox == (20.999, 105.799, 21.002, 105.802)


def test_blast_radius_of_single_device_is_itself(topology):
    radius = topology.blast_radius("CAM-2")
    assert radius.devices == ("CAM-2",)
    assert radius.cabinets == ()


def test_node_for_labels_prefers_most_specific_label(topology):
    assert topology.node_for_labels({"device_id": "CAM-1", "cabinet_id": "CB-1"}).id == "CAM-1"
    assert topology.node_for_labels({"cabinet_id": "CB-1", "site": "s1"}).id == "CB-1"
    assert topology.node_for_labels({"device_id": "UNKNOWN", "cabinet_id": "CB-1"}).id == "CB-1"
    assert topology.node_for_labels({"service": "CAM-1"}) is None


def test_subgraph_lines_mention_siblings_and_upstream(topology):
    text = "\n".join(topology.subgraph_lines("CAM-1"))
    assert "CB-1 [cabinet]" in text
    assert "CAM-2 [device/camera]" in text
    assert "hướng North" in text


@pytest.mark.parametrize(
    "mutate, message",
    [
        (lambda doc: doc["devices"].pop("IOT-1"), "undeclared devices"),
        (lambda doc: doc["devices"].update({"CAM-9": {"type": "camera"}}), "not attached"),
        (lambda doc: doc["devices"]["CAM-1"].update({"type": "drone"}), "type must be one of"),
        (
            lambda doc: doc["sites"]["s2"]["cabinets"]["CB-2"]["switches"]["SW-2"]["ports"].update({2: "CAM-1"}),
            "more than one switch port",
        ),
        (
            lambda doc: doc["sites"]["s1"]["cabinets"]["CB-1"]["switches"]["SW-1"].update({"uplink": "UP-X"}),
            "not declared",
        ),
        (lambda doc: doc["sites"]["s2"]["cabinets"].update({"CB-1": {}}), "duplicate"),
        (lambda doc: doc["devices"]["CAM-1"].update({"geo": {"lat": 200, "lon": 0}}), "out of range"),
    ],
)
def test_invalid_topologies_fail_fast(mutate, message):
    document = copy.deepcopy(BASE)
    mutate(document)
    with pytest.raises(TopologyConfigurationError, match=message):
        parse_topology(document)


def test_device_nodes_carry_their_catalog_spec(topology):
    camera = topology.node("CAM-1")
    assert camera.type_spec is not None
    assert camera.type_spec.code == "camera"
    assert topology.node("CB-1").type_spec is None
    assert set(topology.device_types) == {"camera", "sensor", "controller"}


def test_custom_device_type_from_document():
    document = copy.deepcopy(BASE)
    document["device_types"] = {
        "camera": {"label_vi": "Camera", "icon": "cctv"},
        "sensor": {"label_vi": "Cảm biến", "icon": "radio"},
        "vms": {"label_vi": "VMS", "icon": "signpost"},
    }
    document["devices"]["IOT-1"]["type"] = "vms"
    topology = parse_topology(document)
    assert topology.node("IOT-1").device_type == "vms"
    assert topology.node("IOT-1").type_spec.label_vi == "VMS"


def test_public_dict_exposes_device_type_catalog(topology):
    public = topology.node("CAM-1").as_public_dict()
    assert public["type"]["code"] == "camera"
    assert public["type"]["icon"] == "cctv"
    assert "type" not in topology.node("CB-1").as_public_dict()


def test_site_without_cabinets_is_allowed():
    document = copy.deepcopy(BASE)
    document["sites"]["s3"] = {"display_name": "Empty site"}
    topology = parse_topology(document)
    assert topology.node("s3").kind == "site"


# -- telemetry source / real collectors ----------------------------------------


def test_sites_default_to_simulator_telemetry():
    topology = parse_topology(BASE)
    assert topology.telemetry_source("CAM-1") == "simulator"
    assert topology.sites_by_source("simulator") == ["s1", "s2"]
    assert topology.sites_by_source("real") == []


def test_real_site_is_owned_by_the_gateway_only():
    document = copy.deepcopy(BASE)
    document["sites"]["s2"]["telemetry_source"] = "real"
    topology = parse_topology(document)
    assert topology.telemetry_source("CAM-3") == "real"
    assert topology.sites_by_source("real") == ["s2"]
    simulated = topology.restricted_to_source("simulator")
    assert "CAM-3" not in simulated and "CB-2" not in simulated
    assert {node.id for node in simulated.devices()} == {"CAM-1", "CAM-2", "IOT-1"}
    assert topology.node("s2").as_public_dict()["attributes"]["telemetry_source"] == "real"


def test_unknown_telemetry_source_is_rejected():
    document = copy.deepcopy(BASE)
    document["sites"]["s1"]["telemetry_source"] = "snmp"
    with pytest.raises(TopologyConfigurationError, match="telemetry_source"):
        parse_topology(document)


def test_switch_keeps_probe_attributes_but_does_not_publish_them():
    document = copy.deepcopy(BASE)
    document["sites"]["s1"]["cabinets"]["CB-1"]["switches"]["SW-1"].update(
        {"probe_host": "192.168.0.1", "probe_port": 80}
    )
    node = parse_topology(document).node("SW-1")
    assert node.attributes == {"probe_host": "192.168.0.1", "probe_port": 80}
    assert node.as_public_dict()["attributes"] == {}


def test_lab_inventory_merges_into_the_seed_topology():
    from tests.unit.its.hybrid_doc import hybrid_topology

    topology = hybrid_topology()
    assert topology.sites_by_source("real") == ["lab-vdt"]
    assert topology.cabinet_of("CAM-LAB-02") == "CB-LAB-01"
    assert topology.node("CAM-LAB-01").attributes["rtsp_credential_env"] == "LAB_CAM01_RTSP"
    public = topology.node("CAM-LAB-01").as_public_dict()["attributes"]
    assert not {"rtsp_host", "rtsp_path", "rtsp_credential_env"} & set(public)


MIXED = {
    "device_types": {
        "camera": {"poe_watts": 9.5},
        "controller": {"poe_watts": 0, "family": "signal_controller"},
    },
    "sites": {
        "s1": {
            "uplinks": {"UP-1": {"kind": "fiber"}},
            "cabinets": {
                "CB-1": {"switches": {"SW-1": {"uplink": "UP-1", "ports": {1: "CAM-1", 2: "TSC-1"}}}}
            },
        }
    },
    "devices": {"CAM-1": {"type": "camera"}, "TSC-1": {"type": "controller"}},
}


@pytest.fixture
def mixed():
    return parse_topology(copy.deepcopy(MIXED))


def test_edges_are_typed_from_node_kinds(mixed):
    edges = {(edge.parent, edge.child): (edge.relation, edge.effect) for edge in mixed.edges()}
    assert edges[("CB-1", "SW-1")] == ("power", "down")
    assert edges[("UP-1", "SW-1")] == ("network", "unreachable")
    assert edges[("SW-1", "CAM-1")] == ("network", "down")
    assert edges[("SW-1", "TSC-1")] == ("network", "unreachable")
    assert edges[("CB-1", "TSC-1")] == ("power", "down")
    assert ("CB-1", "CAM-1") not in edges


def test_switch_failure_kills_poe_devices_but_only_isolates_others(mixed):
    assert mixed.impact("SW-1") == {"SW-1": "down", "CAM-1": "down", "TSC-1": "unreachable"}


def test_cabinet_power_failure_takes_everything_down(mixed):
    assert mixed.impact("CB-1") == {"CB-1": "down", "SW-1": "down", "CAM-1": "down", "TSC-1": "down"}


def test_uplink_cut_leaves_everything_running_but_unreachable(mixed):
    assert mixed.impact("UP-1") == {
        "UP-1": "down", "SW-1": "unreachable", "CAM-1": "unreachable", "TSC-1": "unreachable"
    }


def test_down_wins_regardless_of_failed_root_order(mixed):
    expected = {"UP-1": "down", "CB-1": "down", "SW-1": "down", "CAM-1": "down", "TSC-1": "down"}
    assert mixed.impact(["UP-1", "CB-1"]) == expected
    assert mixed.impact(["CB-1", "UP-1"]) == expected


def test_blast_radius_splits_down_and_unreachable_devices(mixed):
    radius = mixed.blast_radius("SW-1")
    assert radius.devices == ("CAM-1", "TSC-1")
    assert radius.down_devices == ("CAM-1",)
    assert radius.unreachable_devices == ("TSC-1",)
    data = radius.as_dict()
    assert data["down_devices"] == ["CAM-1"]
    assert data["unreachable_devices"] == ["TSC-1"]


def test_node_family_comes_from_catalog(mixed):
    assert mixed.node("CAM-1").family == "ip_camera"
    assert mixed.node("TSC-1").family == "signal_controller"
    assert mixed.node("SW-1").family is None


def test_subgraph_lines_state_failure_impact(mixed):
    lines = mixed.subgraph_lines("SW-1")
    assert "If this node fails: down=CAM-1; unreachable (still running)=TSC-1" in lines

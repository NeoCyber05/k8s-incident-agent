from __future__ import annotations

from aiops_its.its.heatmap import aggregate_failures
from aiops_its.its.topology import default_topology_path, load_topology


def test_counts_alerts_per_node_and_normalises_weight():
    topology = load_topology(default_topology_path())
    labels = [
        {"domain": "its", "device_id": "CAM-01"},
        {"domain": "its", "device_id": "CAM-01"},
        {"domain": "its", "cabinet_id": "CB-01"},
        {"domain": "it", "device_id": "CAM-01"},          # not ITS: ignored
        {"domain": "its", "device_id": "UNKNOWN-9"},      # not in topology: ignored
    ]
    points = aggregate_failures(topology, labels)
    by_id = {p["node_id"]: p for p in points}
    assert by_id["CAM-01"]["count"] == 2
    assert by_id["CAM-01"]["weight"] == 1.0
    assert by_id["CB-01"]["weight"] == 0.5
    assert set(by_id) == {"CAM-01", "CB-01"}
    assert {"lat", "lon"} <= set(by_id["CAM-01"])

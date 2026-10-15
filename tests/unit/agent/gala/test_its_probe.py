"""STRIX on the ITS field: topology graph + poll-round spans localize the root node."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from aiops_its.agent.gala.config import GalaConfig
from aiops_its.agent.gala.its_probe import its_dependency_graph, node_key, probe_spans
from aiops_its.agent.gala.models import IncidentSnapshot
from aiops_its.agent.gala.strix import StrixRanker
from aiops_its.its.simulator.engine import FieldSimulator
from aiops_its.its.topology import default_topology_path, load_topology


def _rank(topology, inject, baseline_polls=20, fault_polls=6):
    # STRIX reads a window around tau, so most polls predate the fault (p50 = healthy baseline).
    simulator = FieldSimulator(topology, seed=7)
    snapshots = []
    for i in range(baseline_polls + fault_polls):
        if i == baseline_polls:
            inject(simulator)
        simulator.advance(5)
        snapshots.append(simulator.snapshot(now=1_790_000_000 + i * 5))
    start = datetime.fromtimestamp(snapshots[0].taken_at, tz=timezone.utc)
    end = datetime.fromtimestamp(snapshots[-1].taken_at, tz=timezone.utc)
    snapshot = IncidentSnapshot(
        snapshot_id="its-test", alert_id="a1", target_id="its-field", environment="field",
        namespace="", window_start=start, window_end=end, tau=end, metrics=(), logs=(),
        traces=probe_spans(snapshots, topology), registry_dependencies=(),
        base_evidence_ids=(), unavailable_sources=(),
    )
    ranking = StrixRanker(GalaConfig()).rank(snapshot, its_dependency_graph(topology, end))
    assert ranking.status == "ok", ranking.reason
    return [item.service for item in ranking.items]


@pytest.fixture(scope="module")
def topology():
    return load_topology(default_topology_path(), profile="small")


def test_switch_failure_ranks_switch_above_its_devices(topology):
    switch = topology.nodes("switch")[0]
    ranked = _rank(topology, lambda sim: sim.switch_fail(switch.id))
    assert ranked[0] == node_key(switch)


def test_cabinet_power_loss_ranks_cabinet_first(topology):
    cabinet = topology.nodes("cabinet")[0]
    ranked = _rank(topology, lambda sim: sim.grid_off(cabinet.id, ups_remaining_ratio=0))
    assert ranked[0] == node_key(cabinet)


@pytest.mark.parametrize(
    "pick",
    [
        # A camera at an alphabetically late site: equal phi2 must not break by name.
        lambda t: next(n for n in t.devices() if n.device_type == "camera"),
        # A separately powered sensor: its extra power edge must not halve phi2.
        lambda t: next(n for n in t.devices() if n.type_spec and n.type_spec.switch_loss_effect == "unreachable"),
    ],
    ids=["camera", "separately_powered_sensor"],
)
def test_single_device_failure_ranks_device_first(topology, pick):
    device = pick(topology)
    ranked = _rank(topology, lambda sim: sim.device_fail(device.id))
    assert ranked[0] == node_key(device)

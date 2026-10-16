"""STRIX on the ITS field: topology graph + poll-round spans localize the root node."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from aiops_its.agent.gala import runner
from aiops_its.agent.gala.config import GalaConfig
from aiops_its.agent.gala.fusion import fuse_rankings
from aiops_its.agent.gala.its_probe import field_config, field_rankings, its_dependency_graph, node_key, probe_spans
from aiops_its.agent.gala.models import IncidentScope, IncidentSnapshot
from aiops_its.agent.gala.strix import StrixRanker
from aiops_its.its.simulator.engine import FieldSimulator
from aiops_its.its.telemetry.documents import snapshot_documents
from aiops_its.its.topology import default_topology_path, load_topology

SCOPE = IncidentScope(target_id="its", environment="field", namespace="its-field")


def _history(topology, inject, baseline_polls=20, fault_polls=6, step=5, alert_lag_polls=0):
    """``its_telemetry`` documents of a simulated window; returns (docs, alert time)."""
    # STRIX reads a window around tau, so most polls predate the fault (p50 = healthy baseline).
    simulator = FieldSimulator(topology, seed=7)
    docs = []
    for i in range(baseline_polls + fault_polls):
        if i == baseline_polls:
            inject(simulator)
        simulator.advance(step)
        docs.extend(snapshot_documents(simulator.snapshot(now=1_790_000_000 + i * step)))
    alert_at = 1_790_000_000 + (baseline_polls + alert_lag_polls) * step
    return docs, datetime.fromtimestamp(alert_at, tz=timezone.utc)


def _snapshot(tau, traces=()):
    return IncidentSnapshot(
        snapshot_id="its-test", alert_id="a1", target_id=SCOPE.target_id, environment=SCOPE.environment,
        namespace=SCOPE.namespace, window_start=tau, window_end=tau, tau=tau, metrics=(), logs=(),
        traces=traces, registry_dependencies=(), base_evidence_ids=(), unavailable_sources=(),
    )


def _rank(topology, inject):
    docs, tau = _history(topology, inject)
    snapshot = _snapshot(tau, probe_spans(docs, topology, SCOPE))
    ranking = StrixRanker(GalaConfig()).rank(snapshot, its_dependency_graph(topology, SCOPE, tau))
    assert ranking.status == "ok", ranking.reason
    return [item.service for item in ranking.items]


@pytest.fixture(scope="module")
def topology():
    return load_topology(default_topology_path(), profile="small")


def test_switch_failure_ranks_switch_above_its_devices(topology):
    switch = topology.nodes("switch")[0]
    ranked = _rank(topology, lambda sim: sim.switch_fail(switch.id))
    assert ranked[0] == node_key(SCOPE, switch.id)


def test_cabinet_power_loss_ranks_cabinet_first(topology):
    cabinet = topology.nodes("cabinet")[0]
    ranked = _rank(topology, lambda sim: sim.grid_off(cabinet.id, ups_remaining_ratio=0))
    assert ranked[0] == node_key(SCOPE, cabinet.id)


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
    assert ranked[0] == node_key(SCOPE, device.id)


def _field_fusion(topology, inject):
    """(STRIX status, fused top-1) the runner would get for a field alert."""
    # Real collectors poll every 15 s and alerts fire after a ``for:`` delay (here two polls).
    docs, alert_at = _history(topology, inject, fault_polls=10, step=15, alert_lag_polls=2)
    strix, fcadl = field_rankings(_snapshot(alert_at), docs, topology, GalaConfig())
    fused = fuse_rankings([strix, fcadl], field_config(GalaConfig()))
    return strix.status, fused.top_candidates[0].service


@pytest.mark.parametrize(
    ("kind", "inject"),
    [
        ("switch", lambda sim, node_id: sim.switch_fail(node_id)),
        # FC-ADL alone misses a cabinet power loss; the outage weight on STRIX must carry it.
        ("cabinet", lambda sim, node_id: sim.grid_off(node_id, ups_remaining_ratio=0)),
    ],
    ids=["switch_fail", "grid_off"],
)
def test_outage_fuses_both_rankers_and_finds_the_root(topology, kind, inject):
    node = topology.nodes(kind)[0]
    strix_status, top = _field_fusion(topology, lambda sim: inject(sim, node.id))
    assert strix_status == "ok"
    assert top == node_key(SCOPE, node.id)


@pytest.mark.parametrize(
    ("kind", "inject"),
    [
        ("cabinet", lambda sim, node_id: sim.fan_fail(node_id)),
        ("camera", lambda sim, node_id: sim.lens_degrade(node_id, drop_per_minute=0.2)),
        ("camera", lambda sim, node_id: sim.latency_fault(node_id)),
    ],
    ids=["fan_fail", "lens_degrade", "latency_fault"],
)
def test_degradation_abstains_strix_and_finds_the_root_despite_alert_lag(topology, kind, inject):
    nodes = topology.nodes("cabinet") if kind == "cabinet" else [n for n in topology.devices() if n.device_type == "camera"]
    node = nodes[0]
    strix_status, top = _field_fusion(topology, lambda sim: inject(sim, node.id))
    assert strix_status == "insufficient_data"
    assert top == node_key(SCOPE, node.id)


async def test_runner_ranks_from_the_alert_sites_telemetry_window(topology, monkeypatch):
    switch = topology.nodes("switch")[0]
    docs, tau = _history(topology, lambda sim: sim.switch_fail(switch.id))
    queries = []

    class FakeRepository:
        def __init__(self, db):
            pass

        async def site_window(self, site, start, end):
            queries.append((site, start, end))
            return [doc for doc in docs if doc["meta"]["site"] == site and start <= doc["ts"] <= end]

    monkeypatch.setattr(runner, "TelemetryRepository", FakeRepository)
    monkeypatch.setattr(runner, "get_mongo_database", lambda: None)
    device = next(n for n in topology.devices() if n.parents[0] == switch.id)

    rankings = await runner._its_field_rankings(_snapshot(tau), topology, device.id, GalaConfig())

    assert queries and queries[0][0] == device.site_id
    assert rankings is not None and rankings[0].items[0].service == node_key(SCOPE, switch.id)


async def test_runner_returns_none_without_history(topology, monkeypatch):
    class EmptyRepository:
        def __init__(self, db):
            pass

        async def site_window(self, site, start, end):
            return []

    monkeypatch.setattr(runner, "TelemetryRepository", EmptyRepository)
    monkeypatch.setattr(runner, "get_mongo_database", lambda: None)
    tau = datetime(2026, 10, 15, tzinfo=timezone.utc)
    assert await runner._its_field_rankings(_snapshot(tau), topology, topology.devices()[0].id, GalaConfig()) is None

"""STRIX inputs for the ITS field: physical topology as graph, poll rounds as traces.

Field devices emit no traces, so each ``FieldSnapshot`` (one collector poll round)
becomes one trace with a span per observed node. A node that is down gets
``duration_ms = timeout_ms``: STRIX phi3 (latency not explained by the callee)
then scores a down node under a live parent as root and a down node under a
down parent as a symptom. Edges run child -> parent, matching STRIX's
caller -> callee orientation (the child depends on the parent).
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime, timezone

from aiops_its.agent.gala.models import DependencyGraph, EdgeObservation, ServiceKey, TraceSpan
from aiops_its.its.readings import FieldSnapshot
from aiops_its.its.topology import Topology, TopologyNode

ITS_TARGET = "its-field"
ITS_ENVIRONMENT = "field"


def node_key(node: TopologyNode) -> ServiceKey:
    return ServiceKey(ITS_TARGET, ITS_ENVIRONMENT, node.site_id, node.id)


def its_dependency_graph(topology: Topology, observed_at: datetime) -> DependencyGraph:
    # Declared parents only: the derived switch-cabinet power edge duplicates a path via the
    # switch and would halve phi2 (out-degree) for every separately powered sensor.
    edges = tuple(
        EdgeObservation(
            caller=node_key(node),
            callee=node_key(topology.node(parent_id)),
            source="registry",
            observed_at=observed_at,
            call_count=0,
            error_count=0,
            latency_ms=(),
            evidence_ids=(),
            propagates_failure=True,
            causal_claim_allowed=True,
        )
        for node in topology.nodes()
        for parent_id in node.parents
        if topology.node(parent_id).kind != "site"  # sites are not observable, so never a candidate
    )
    return DependencyGraph(edges=edges)


def _node_status(snapshot: FieldSnapshot) -> dict[str, tuple[bool, float | None]]:
    """node id -> (up, measured latency ms)."""
    status: dict[str, tuple[bool, float | None]] = {}
    for device in snapshot.devices:
        latency = device.rtsp_response_latency_seconds
        status[device.device_id] = (device.up, None if latency is None else latency * 1000)
    for cabinet in snapshot.cabinets:
        powered = cabinet.power_supply_ok or cabinet.ups_battery_ratio > 0
        status[cabinet.cabinet_id] = (cabinet.reachable and powered, None)
    for switch in snapshot.switches:
        status[switch.switch_id] = (switch.up, None)
    for uplink in snapshot.uplinks:
        status[uplink.uplink_id] = (uplink.up, None)
    return status


def probe_spans(
    snapshots: Iterable[FieldSnapshot],
    topology: Topology,
    *,
    timeout_ms: float = 5000.0,
) -> tuple[TraceSpan, ...]:
    spans: list[TraceSpan] = []
    for snapshot in snapshots:
        trace_id = f"its-poll:{snapshot.taken_at}"
        started_at = datetime.fromtimestamp(snapshot.taken_at, tz=timezone.utc)
        status = _node_status(snapshot)
        for node_id, (up, latency_ms) in status.items():
            node = topology.get(node_id)
            if node is None:
                continue
            parent = topology.get(node.parents[0]) if node.parents else None
            spans.append(
                TraceSpan(
                    trace_id=trace_id,
                    span_id=f"{trace_id}:{node_id}",
                    parent_span_id=(
                        f"{trace_id}:{parent.id}" if parent is not None and parent.id in status else None
                    ),
                    service=node_key(node),
                    operation=f"poll {node.kind}",
                    started_at=started_at,
                    duration_ms=(latency_ms or 0.0) if up else timeout_ms,
                    error=not up,
                    evidence_id=f"its_probe:{snapshot.taken_at}:{node_id}",
                    source="its_probe",
                )
            )
    return tuple(spans)


__all__ = ["ITS_ENVIRONMENT", "ITS_TARGET", "its_dependency_graph", "node_key", "probe_spans"]

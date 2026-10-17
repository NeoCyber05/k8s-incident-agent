"""TOPOLOGY evidence for ITS alerts: dependency subgraph + live field state.

The item is deterministic and citable (``ev-topology-...``) so the LLM can
ground a Patient-0 claim in it under the existing citation rules. The blast
radius and the most-upstream failing dependency are computed here from the
topology, never inferred by the model.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Any

import httpx

from aiops_its.its.health import FieldTrends, query_trends, score_node
from aiops_its.its.live import LiveFieldState, query_live_state
from aiops_its.its.topology import Topology, load_configured_topology
from aiops_its.platform_kernel.config import settings
from aiops_its.platform_kernel.observability import get_logger
from aiops_its.rca.evidence import EvidenceItem, sanitize_identifier

logger = get_logger("aiops_its.its.evidence")

TEMPLATE_ID = "its_topology_context"


# A common cause is inferred only when most of a node's devices fail together; the
# 3-device / 80% floor keeps one or two coincident device faults from implicating a parent.
COMMON_CAUSE_MIN_DEVICES = 3
COMMON_CAUSE_MIN_SHARE = 0.8
HEALTH_METRIC = {"cabinet": "its_cabinet_power_supply_ok", "switch": "its_switch_up", "uplink": "its_uplink_up"}


def inferred_common_cause(topology: Topology, node_id: str, live: LiveFieldState) -> tuple[int, str] | None:
    """(tier, reason) when ``node_id``'s observed devices are mostly down together.

    Tier 1: the node's own health metric is missing (it cannot report). Tier 2: it reports
    healthy, so the shared cause sits at it without it being down (e.g. a PoE budget).
    A device whose loss is explained by an observed failure outside this node's subtree
    (e.g. the site uplink for a cabinet) does not count.
    """
    node = topology.node(node_id)
    if node.kind not in HEALTH_METRIC:
        return None
    subtree = {node_id, *topology.descendants(node_id)}
    observed = [
        device for device in topology.descendants(node_id)
        if topology.node(device).kind == "device" and live.value(device, "its_device_up") is not None
    ]
    down = [
        device for device in observed
        if live.value(device, "its_device_up") == 0
        and not any(a not in subtree and live.is_failing(topology, a) for a in topology.ancestors(device))
    ]
    if len(down) < COMMON_CAUSE_MIN_DEVICES or len(down) < COMMON_CAUSE_MIN_SHARE * len(observed):
        return None
    if live.value(node_id, HEALTH_METRIC[node.kind]) is None:
        return 1, f"inferred: no {node.kind} telemetry, {len(down)}/{len(observed)} downstream devices unreachable"
    return 2, f"inferred: {len(down)}/{len(observed)} downstream devices unreachable together while {node.kind} reports up"


def most_upstream_failure(topology: Topology, node_id: str, live: LiveFieldState) -> tuple[str, str] | None:
    """Farthest-upstream failure on the node's dependency path.

    Observed failures win ties over inferred common causes at the same depth.
    """
    failing = []
    for candidate in [node_id, *topology.ancestors(node_id)]:
        if reason := live.is_failing(topology, candidate):
            failing.append((topology.depth(candidate), 0, candidate, reason))
        elif inferred := inferred_common_cause(topology, candidate, live):
            tier, reason = inferred
            failing.append((topology.depth(candidate), tier, candidate, reason))
    if not failing:
        return None
    _, _, candidate, reason = min(failing)
    return candidate, reason


class ItsTopologyEvidenceProvider:
    def __init__(
        self,
        topology: Topology | None = None,
        *,
        prometheus_url: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.topology = topology or load_configured_topology()
        self.prometheus_url = (prometheus_url or settings.PROMETHEUS_URL).rstrip("/")
        self.transport = transport

    async def live_state(self, site_id: str) -> LiveFieldState:
        return await query_live_state(self.prometheus_url, site_id=site_id, transport=self.transport)

    async def trends(self, site_id: str) -> FieldTrends:
        return await query_trends(self.prometheus_url, site_id=site_id, transport=self.transport)

    async def _health_lines(self, site_nodes: list[Any], live: LiveFieldState, metadata: dict[str, Any]) -> list[str]:
        """Deterministic trend forecasts so the model can explain predictive alerts."""
        try:
            trends = await self.trends(site_nodes[0].site_id) if site_nodes else FieldTrends({})
        except Exception as exc:  # pragma: no cover - network dependent
            logger.warning(f"ITS trend query failed: {exc}")
            return ["HEALTH FORECAST: UNAVAILABLE (trend query failed)"]
        lines = ["HEALTH SCORE AND FORECAST (linear trend over a sliding window, deterministic):"]
        forecasts: list[dict[str, Any]] = []
        for item in site_nodes:
            result = score_node(self.topology, live, trends, item.id)
            if result.score is None or (result.score >= 80 and not result.forecasts):
                continue
            weak = ", ".join(f"{c.label} {c.score:.0f} ({c.detail})" for c in result.components if c.score < 80)
            lines.append(f"  - {item.id} score={result.score}/100 grade={result.grade}" + (f" weak: {weak}" if weak else ""))
            for forecast in result.forecasts:
                lines.append(
                    f"    FORECAST {forecast.kind}: {forecast.metric} {forecast.current:.2f} -> "
                    f"{forecast.threshold:.2f} in ~{forecast.eta_seconds:.0f}s "
                    f"(slope {forecast.slope_per_second:+.4f}/s)"
                )
                forecasts.append({"node_id": item.id, "kind": forecast.kind, "eta_seconds": round(forecast.eta_seconds)})
        if len(lines) == 1:
            lines.append("  - all nodes score >= 80, no threshold crossing forecast")
        metadata["forecasts"] = forecasts
        return lines

    async def collect(self, labels: Mapping[str, Any], window: Mapping[str, Any]) -> list[EvidenceItem]:
        node = self.topology.node_for_labels(labels)
        if node is None:
            return []
        site_id = node.site_id

        live: LiveFieldState | None = None
        try:
            live = await self.live_state(site_id)
        except Exception as exc:  # pragma: no cover - network dependent
            logger.warning(f"ITS live state query failed: {exc}")

        lines = [
            "ITS TOPOLOGY CONTEXT (deterministic, from config/its_topology.yaml)",
            *self.topology.subgraph_lines(node.id),
        ]
        metadata: dict[str, Any] = {"node_id": node.id, "site": site_id, "live_state_available": live is not None}
        parsed: list[dict[str, Any]] = []

        suspected = None
        if live is not None:
            site_nodes = [
                item
                for item in self.topology.nodes()
                if item.site_id == site_id and item.kind != "site"
            ]
            lines.append(f"LIVE FIELD STATE (site {site_id}, instant query):")
            for item in site_nodes:
                lines.append(f"  - {live.describe(self.topology, item.id)}")
                parsed.append({"node_id": item.id, "kind": item.kind, **live.samples.get(item.id, {})})
            suspected = most_upstream_failure(self.topology, node.id, live)
            down_devices = sorted(
                item.id
                for item in site_nodes
                if item.kind == "device" and live.value(item.id, "its_device_up") == 0
            )
            metadata["down_devices"] = down_devices
            metadata["failing_nodes"] = {
                item.id: reason for item in site_nodes if (reason := live.is_failing(self.topology, item.id))
            }
            lines.extend(await self._health_lines(site_nodes, live, metadata))
        else:
            lines.append("LIVE FIELD STATE: UNAVAILABLE (Prometheus query failed)")

        root_for_radius = suspected[0] if suspected else node.id
        radius = self.topology.blast_radius(root_for_radius)
        metadata["blast_radius"] = radius.as_dict()
        if suspected:
            metadata["suspected_root"] = {"node_id": suspected[0], "reason": suspected[1]}
            lines.append(
                f"MOST UPSTREAM OBSERVED FAILURE on the dependency path of {node.id}: "
                f"{suspected[0]} ({suspected[1]})"
            )
        lines.append(
            f"DETERMINISTIC BLAST RADIUS if {root_for_radius} is the root: devices="
            f"{list(radius.devices)} switches={list(radius.switches)} sites={list(radius.sites)}"
        )

        excerpt = "\n".join(lines)
        evidence_id = f"ev-topology-{sanitize_identifier(site_id)}-{sanitize_identifier(node.id)}"[:64]
        return [
            EvidenceItem(
                id=evidence_id,
                type="TOPOLOGY",
                query_template_id=TEMPLATE_ID,
                parameters={"site": site_id, "node_id": node.id},
                time_range={"start": window.get("start"), "end": window.get("end")},
                checksum=hashlib.sha256(excerpt.encode("utf-8")).hexdigest(),
                redacted_excerpt=excerpt,
                freshness=datetime.now(timezone.utc),
                parsed=parsed,
                metadata=metadata,
            )
        ]

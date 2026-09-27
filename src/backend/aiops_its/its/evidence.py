"""TOPOLOGY evidence for ITS alerts: dependency subgraph + live field state.

The item is deterministic and citable (``ev-topology-...``) so the LLM can
ground a Patient-0 claim in it under the existing citation rules. The blast
radius and the most-upstream failing dependency are computed here from the
topology, never inferred by the model.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timezone
import hashlib
from typing import Any

import httpx

from aiops_its.its.live import LiveFieldState, query_live_state
from aiops_its.its.topology import Topology, load_configured_topology
from aiops_its.platform_kernel.config import settings
from aiops_its.platform_kernel.observability import get_logger
from aiops_its.rca.evidence import EvidenceItem, sanitize_identifier

logger = get_logger("aiops_its.its.evidence")

TEMPLATE_ID = "its_topology_context"


def most_upstream_failure(topology: Topology, node_id: str, live: LiveFieldState) -> tuple[str, str] | None:
    """Farthest-upstream observed failure on the node's dependency path."""
    failing = [
        (topology.depth(candidate), candidate, reason)
        for candidate in [node_id, *topology.ancestors(node_id)]
        if (reason := live.is_failing(topology, candidate))
    ]
    if not failing:
        return None
    _, candidate, reason = min(failing)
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

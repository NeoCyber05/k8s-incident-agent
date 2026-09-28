"""Live field-state tools: node health and most upstream failure."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Any

from pydantic import Field

from aiops_its.agent.tools.base import ToolResult
from aiops_its.agent.tools.its.base import (
    MAX_NODES_PER_CALL,
    ItsLiveTool,
    ItsNodeArgs,
    StrictArgs,
    field_state_unavailable,
    logger,
)
from aiops_its.its.evidence import ItsTopologyEvidenceProvider
from aiops_its.its.health import FieldTrends, score_node
from aiops_its.its.live import LiveFieldState
from aiops_its.its.topology import LABEL_KEY_BY_KIND

EVIDENCE_WINDOW = timedelta(minutes=15)


class InspectItsFieldStateArgs(StrictArgs):
    site_id: str | None = Field(
        default=None,
        max_length=64,
        description="Limit the snapshot to one site, e.g. 'nga-tu-so'. Omit to inspect every site.",
    )
    node_ids: list[str] | None = Field(
        default=None,
        min_length=1,
        max_length=MAX_NODES_PER_CALL,
        description="Only report these node IDs. Omit to report every node in scope.",
    )


class InspectItsFieldStateTool(ItsLiveTool):
    name = "inspect_its_field_state"
    description = (
        "Live health of ITS field nodes (cabinets, switches, uplinks, cameras, sensors): online/degraded/"
        "critical/offline with reasons, the raw metrics, a 0-100 health score and short-horizon failure "
        "forecasts (overheat, UPS exhaustion, lens degradation)."
    )
    args_schema = InspectItsFieldStateArgs

    async def execute(self, **kwargs: Any) -> ToolResult:
        site_id: str | None = kwargs.get("site_id")
        node_ids: list[str] | None = kwargs.get("node_ids")
        if unknown := self._unknown_nodes([*(node_ids or []), *([site_id] if site_id else [])]):
            return unknown

        topology = self.topology
        selected = node_ids or [
            node.id
            for node in topology.nodes()
            if node.kind != "site" and (site_id is None or node.site_id == site_id)
        ]
        # One site in scope keeps the Prometheus query bounded to that site.
        sites = {topology.site_of(node_id) for node_id in selected}
        query_site = site_id or (next(iter(sites)) if len(sites) == 1 else None)

        live, trends = await asyncio.gather(
            self._live_state(query_site), self._trends(query_site), return_exceptions=True
        )
        if isinstance(live, BaseException):
            return field_state_unavailable(live)
        if isinstance(trends, BaseException):
            # Trends only refine the score; live health is still accurate without them.
            logger.warning(f"ITS trend query failed: {trends}")
            trends = FieldTrends({})

        nodes = {node_id: self._node_status(live, trends, node_id) for node_id in selected}
        not_online = [f"{node_id} {status['health']}" for node_id, status in nodes.items() if status["health"] != "online"]
        summary = (
            f"{len(not_online)} of {len(nodes)} node(s) not online: {', '.join(not_online)}."
            if not_online
            else f"All {len(nodes)} node(s) online."
        )
        return ToolResult(status="success", summary=summary, data={"nodes": nodes})

    def _node_status(self, live: LiveFieldState, trends: FieldTrends, node_id: str) -> dict[str, Any]:
        health, reasons = live.health(self.topology, node_id)
        score = score_node(self.topology, live, trends, node_id).as_dict()
        return {
            "kind": self.topology.node(node_id).kind,
            "health": health,
            "reasons": reasons,
            "score": score["score"],
            "grade": score["grade"],
            "forecasts": score["forecasts"],
            "metrics": live.samples.get(node_id, {}),
        }


class LocateItsUpstreamFailureTool(ItsLiveTool):
    name = "locate_its_upstream_failure"
    description = (
        "Find the most upstream failed dependency of an ITS node (e.g. a camera that is offline because its "
        "cabinet lost power). Separates the root fault from downstream symptoms, returns its blast radius "
        "and a citable TOPOLOGY evidence item, and says whether a remote device action can help."
    )
    args_schema = ItsNodeArgs

    async def execute(self, **kwargs: Any) -> ToolResult:
        node_id: str = kwargs["node_id"]
        if unknown := self._unknown_nodes([node_id]):
            return unknown
        node = self.topology.node(node_id)

        provider = ItsTopologyEvidenceProvider(
            self.topology, prometheus_url=self.prometheus_url, transport=self.transport
        )
        now = datetime.now(timezone.utc)
        window = {"start": (now - EVIDENCE_WINDOW).isoformat(), "end": now.isoformat()}
        items = await provider.collect({LABEL_KEY_BY_KIND[node.kind]: node_id}, window)
        evidence = items[0]
        if not evidence.metadata.get("live_state_available"):
            return ToolResult(
                status="error",
                summary="Live ITS field telemetry is unavailable (Prometheus query failed); "
                "only the static topology is known. Use inspect_its_topology instead.",
                error="FieldStateUnavailable",
            )

        suspected = evidence.metadata.get("suspected_root")
        root_is_device = bool(suspected) and self.topology.node(suspected["node_id"]).kind == "device"
        return ToolResult(
            status="success",
            summary=self._summarize(node_id, suspected, root_is_device, evidence.metadata["blast_radius"]),
            data={
                "node_id": node_id,
                "suspected_root": suspected,
                "remote_remediation_applicable": root_is_device,
                "blast_radius": evidence.metadata["blast_radius"],
                "down_devices": evidence.metadata.get("down_devices", []),
                "forecasts": evidence.metadata.get("forecasts", []),
                "excerpt": evidence.redacted_excerpt,
            },
            evidence_items=items,
        )

    @staticmethod
    def _summarize(
        node_id: str, suspected: dict[str, str] | None, root_is_device: bool, radius: dict[str, Any]
    ) -> str:
        if not suspected:
            return f"No failure observed on the dependency path of {node_id}."
        root = (
            f"Most upstream failure for {node_id}: {suspected['node_id']} ({suspected['reason']}), "
            f"affecting {len(radius['devices'])} device(s)."
        )
        if root_is_device:
            return f"{root} The device itself failed; a PoE reset or reboot may recover it."
        return f"{root} The fault is upstream of the devices; remote device actions will not help."

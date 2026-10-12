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
        "Live health of ITS field nodes (cabinets, switches, uplinks and every device type in the catalog): "
        "online/degraded/critical/offline with reasons, the raw metrics, a 0-100 health score and short-horizon "
        "failure forecasts (overheat, UPS exhaustion, lens degradation). Device metrics declared in the catalog "
        "are judged against their warning/critical thresholds."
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
        root_kind = self.topology.node(suspected["node_id"]).kind if suspected else None
        # A real device whose host no longer answers at all (no TCP, no MQTT) while its cabinet
        # and switch are healthy has lost power or cabling locally: a power cycle cannot fix that.
        host_silent = bool(suspected) and root_kind == "device" and any(
            item.get("node_id") == suspected["node_id"] and item.get("its_device_host_reachable") == 0
            for item in evidence.parsed
        )
        failing = evidence.metadata.get("failing_nodes", {})
        healthy_upstream = [
            ancestor
            for ancestor in self.topology.ancestors(node_id)
            if self.topology.node(ancestor).kind != "site" and ancestor not in failing
        ]
        recommended = (
            self._recommended_action(suspected["node_id"], root_kind, host_silent=host_silent) if suspected else None
        )
        root_is_device = bool(recommended and recommended["tool"] in ("its_reset_poe_port", "its_reboot_device"))
        return ToolResult(
            status="success",
            summary=self._summarize(
                node_id, suspected, healthy_upstream, recommended, evidence.metadata["blast_radius"]
            ),
            data={
                "node_id": node_id,
                "suspected_root": suspected,
                "root_kind": root_kind,
                "remote_remediation_applicable": root_is_device,
                "host_silent": host_silent,
                "healthy_upstream": healthy_upstream,
                "recommended_action": recommended,
                "blast_radius": evidence.metadata["blast_radius"],
                "down_devices": evidence.metadata.get("down_devices", []),
                "forecasts": evidence.metadata.get("forecasts", []),
                "excerpt": evidence.redacted_excerpt,
            },
            evidence_items=items,
        )

    def _recommended_action(
        self, root_id: str, root_kind: str | None, *, host_silent: bool = False
    ) -> dict[str, Any]:
        """Next remediation step for Patient-0; still needs a proposal and human approval."""
        root = self.topology.node(root_id)
        if root_kind == "device" and host_silent:
            return {
                "tool": "its_create_field_work_order",
                "node_id": root.id,
                "category": "device_hardware",
                "priority": "P2",
            }
        if root_kind == "device":
            actions = root.type_spec.allowed_actions if root.type_spec else ()
            if "reset_poe_port" not in actions or root.type_spec.poe_watts <= 0:
                if "reboot_device" in actions:
                    return {"tool": "its_reboot_device", "device_id": root.id}
                return {"tool": "its_create_field_work_order", "node_id": root.id, "category": "device_hardware", "priority": "P2"}
            return {
                "tool": "its_reset_poe_port",
                "device_id": root.id,
                "switch_id": root.parents[0] if root.parents else None,
                "switch_port": root.attributes.get("switch_port"),
            }
        category = "power" if root_kind == "cabinet" else "network"
        return {"tool": "its_create_field_work_order", "node_id": root.id, "category": category, "priority": "P1"}

    @staticmethod
    def _summarize(
        node_id: str,
        suspected: dict[str, str] | None,
        healthy_upstream: list[str],
        recommended: dict[str, Any] | None,
        radius: dict[str, Any],
    ) -> str:
        if not suspected:
            return f"No failure observed on the dependency path of {node_id}."
        root = (
            f"Most upstream failure for {node_id}: {suspected['node_id']} ({suspected['reason']}), "
            f"affecting {len(radius['devices'])} device(s)."
        )
        healthy = f" Healthy upstream: {', '.join(healthy_upstream)}." if healthy_upstream else ""
        if recommended and recommended["tool"] == "its_reset_poe_port":
            port = (
                f" (port {recommended['switch_port']} of {recommended['switch_id']})"
                if recommended.get("switch_id") and recommended.get("switch_port")
                else ""
            )
            return (
                f"{root}{healthy} The device itself failed (likely PoE/firmware hang); "
                f"a PoE reset{port} or reboot may recover it."
            )
        if recommended and recommended.get("category") == "device_hardware":
            return (
                f"{root}{healthy} Field inspection of power, cabling or sensor calibration is needed. "
                f"An unsupported remote reset will not help; a field work order for {suspected['node_id']} is recommended."
            )
        if recommended and recommended["tool"] == "its_reboot_device":
            return f"{root}{healthy} A supported device reboot may recover its service; approval is required."
        symptom = (
            f" {node_id} is a downstream symptom of {suspected['node_id']}."
            if suspected["node_id"] != node_id
            else ""
        )
        return (
            f"{root}{symptom} The fault is upstream of the devices; remote device actions will not help; "
            f"a field work order for {suspected['node_id']} is needed."
        )

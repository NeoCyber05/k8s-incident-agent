"""Static topology tools: dependency chain and blast radius."""

from __future__ import annotations

from typing import Any

from pydantic import Field

from aiops_its.agent.tools.base import ToolResult
from aiops_its.agent.tools.its.base import MAX_NODES_PER_CALL, ItsNodeArgs, ItsTopologyTool, StrictArgs


class ComputeItsBlastRadiusArgs(StrictArgs):
    node_ids: list[str] = Field(
        min_length=1,
        max_length=MAX_NODES_PER_CALL,
        description="Node IDs assumed to have failed, e.g. ['CB-01'].",
    )


class InspectItsTopologyTool(ItsTopologyTool):
    name = "inspect_its_topology"
    description = (
        "Show how an ITS field node is wired: the switch, PoE port, cabinet (power) and uplink it "
        "depends on, sibling devices sharing those dependencies, and everything downstream of it."
    )
    args_schema = ItsNodeArgs

    async def execute(self, **kwargs: Any) -> ToolResult:
        node_id: str = kwargs["node_id"]
        if unknown := self._unknown_nodes([node_id]):
            return unknown
        topology = self.topology
        node = topology.node(node_id)
        upstream = [topology.node(item).as_public_dict() for item in topology.ancestors(node_id)]
        downstream = [topology.node(item).as_public_dict() for item in topology.descendants(node_id)]
        return ToolResult(
            status="success",
            summary=f"{node_id} ({node.kind}) depends on {len(upstream)} upstream node(s) "
            f"and has {len(downstream)} downstream dependent(s).",
            data={
                "node": node.as_public_dict(),
                "cabinet": topology.cabinet_of(node_id),
                "upstream": upstream,
                "downstream": downstream,
                "context": topology.subgraph_lines(node_id),
            },
        )


class ComputeItsBlastRadiusTool(ItsTopologyTool):
    name = "compute_its_blast_radius"
    description = (
        "Compute which devices, switches, cabinets and sites are affected if the given ITS nodes fail. "
        "Use it to size an incident or to answer what-if questions."
    )
    args_schema = ComputeItsBlastRadiusArgs

    async def execute(self, **kwargs: Any) -> ToolResult:
        node_ids: list[str] = kwargs["node_ids"]
        if unknown := self._unknown_nodes(node_ids):
            return unknown
        radius = self.topology.blast_radius(node_ids).as_dict()
        return ToolResult(
            status="success",
            summary=f"Failure of {', '.join(sorted(set(node_ids)))} affects {len(radius['devices'])} device(s) "
            f"across site(s) {', '.join(radius['sites'])}.",
            data=radius,
        )

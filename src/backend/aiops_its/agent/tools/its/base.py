"""Shared bases and argument types for the ITS agent tools."""

from __future__ import annotations

import httpx
from pydantic import BaseModel, ConfigDict, Field

from aiops_its.agent.tools.base import AgentTool, ToolResult
from aiops_its.its.health import FieldTrends, query_trends
from aiops_its.its.live import LiveFieldState, query_live_state
from aiops_its.its.topology import Topology, load_configured_topology
from aiops_its.platform_kernel.config import settings
from aiops_its.platform_kernel.observability import get_logger

logger = get_logger("aiops_its.agent.tools.its")

MAX_NODES_PER_CALL = 20

NODE_ID_FIELD = Field(
    min_length=1,
    max_length=64,
    pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*$",
    description="ITS topology node ID, e.g. 'CAM-01' (device), 'SW-01' (switch), 'CB-01' (cabinet), "
    "'FIBER-NTS-01' (uplink) or 'nga-tu-so' (site).",
)


class StrictArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ItsNodeArgs(StrictArgs):
    node_id: str = NODE_ID_FIELD


class ItsTopologyTool(AgentTool):
    """Base for tools that only need the static field topology."""

    def __init__(self, *, topology: Topology | None = None) -> None:
        self._topology = topology

    @property
    def topology(self) -> Topology:
        if self._topology is None:
            self._topology = load_configured_topology()
        return self._topology

    def _unknown_nodes(self, node_ids: list[str]) -> ToolResult | None:
        unknown = sorted({node_id for node_id in node_ids if node_id not in self.topology})
        if not unknown:
            return None
        return ToolResult(
            status="error",
            summary=f"Unknown ITS topology node(s): {', '.join(unknown)}. Use inspect_its_topology or "
            "inspect_its_field_state to discover valid IDs.",
            error="UnknownNode",
        )


class ItsLiveTool(ItsTopologyTool):
    """Base for tools that also read live collector metrics from Prometheus."""

    def __init__(
        self,
        *,
        topology: Topology | None = None,
        prometheus_url: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        super().__init__(topology=topology)
        self.prometheus_url = prometheus_url or settings.PROMETHEUS_URL
        self.transport = transport

    async def _live_state(self, site_id: str | None) -> LiveFieldState:
        return await query_live_state(self.prometheus_url, site_id=site_id, transport=self.transport)

    async def _trends(self, site_id: str | None) -> FieldTrends:
        return await query_trends(self.prometheus_url, site_id=site_id, transport=self.transport)


def field_state_unavailable(exc: BaseException) -> ToolResult:
    logger.warning(f"ITS live state query failed: {exc}")
    return ToolResult(
        status="error",
        summary="Live ITS field telemetry is unavailable (Prometheus query failed).",
        error="FieldStateUnavailable",
    )

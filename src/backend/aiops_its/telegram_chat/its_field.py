"""Collects ITS field data for the Telegram views; rendering lives in its_presenter."""

from __future__ import annotations

from typing import Any

import httpx
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aiops_its.its.live import LiveFieldState, query_live_state
from aiops_its.its.topology import Topology, get_configured_topology, load_configured_topology
from aiops_its.platform_kernel.config import settings
from aiops_its.platform_kernel.observability import get_logger
from aiops_its.telegram_chat.its_presenter import (
    ItsNodeRow,
    ItsSiteRow,
    render_its_node,
    render_its_overview,
    worst_health,
)
from aiops_its.telegram_chat.menu_presenter import TelegramView

logger = get_logger("aiops_its.telegram_chat.its_field")


def its_enabled() -> bool:
    return bool(settings.ITS_MODULE_ENABLED)


class ItsFieldViews:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession] | None,
        *,
        topology: Topology | None = None,
        prometheus_url: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.session_factory = session_factory
        self._topology = topology
        self.prometheus_url = prometheus_url or settings.PROMETHEUS_URL
        self.transport = transport

    @property
    def topology(self) -> Topology:
        return self._topology if self._topology is not None else load_configured_topology()

    async def _live(self) -> LiveFieldState | None:
        try:
            return await query_live_state(self.prometheus_url, transport=self.transport)
        except Exception as exc:
            logger.warning(f"ITS live state unavailable for Telegram: {exc}")
            return None

    def _row(self, live: LiveFieldState | None, node_id: str) -> ItsNodeRow:
        node = self.topology.node(node_id)
        health, reasons = live.health(self.topology, node_id) if live else ("unknown", [])
        site = self.topology.node(node.site_id)
        return ItsNodeRow(
            node_id=node.id,
            kind=node.kind,
            site_name=site.display_name or site.id,
            health=health,
            reasons=tuple(reasons),
            label=(node.type_spec.label_vi if node.type_spec is not None else node.device_type)
            if node.kind == "device"
            else None,
        )

    async def _open_incidents(self) -> list[dict[str, Any]]:
        if self.session_factory is None:
            return []
        from aiops_its.its.incident_views import list_topology_incidents

        try:
            async with self.session_factory() as session:
                return await list_topology_incidents(session, status="ACTIVE", limit=10)
        except Exception as exc:
            logger.warning(f"ITS incidents unavailable for Telegram: {exc}")
            return []

    async def overview(self) -> TelegramView:
        if self._topology is None:
            await get_configured_topology()  # refresh the store before rendering
        live = await self._live()
        topology = self.topology
        sites: list[ItsSiteRow] = []
        problems: list[ItsNodeRow] = []
        for site in topology.nodes("site"):
            rows = [self._row(live, node.id) for node in topology.nodes() if node.site_id == site.id and node.kind != "site"]
            devices = [row for row in rows if row.kind == "device"]
            sites.append(
                ItsSiteRow(
                    site_id=site.id,
                    name=site.display_name or site.id,
                    devices_online=sum(1 for row in devices if row.health == "online"),
                    devices_total=len(devices),
                    health=worst_health([row.health for row in rows]),
                )
            )
            if live is not None:
                # Infrastructure first: a failed cabinet explains its devices.
                order = {"uplink": 0, "cabinet": 1, "switch": 2, "device": 3}
                problems.extend(
                    sorted(
                        (row for row in rows if row.health not in ("online", "unknown")),
                        key=lambda row: (order.get(row.kind, 9), row.node_id),
                    )
                )
        return render_its_overview(
            available=live is not None,
            sites=sites,
            problems=problems,
            incidents=await self._open_incidents(),
        )

    async def node(self, node_id: str) -> TelegramView | None:
        if self._topology is None:
            await get_configured_topology()  # refresh the store before rendering
        if node_id not in self.topology or self.topology.node(node_id).kind == "site":
            return None
        from aiops_its.agent.tools.its import LocateItsUpstreamFailureTool

        live = await self._live()
        result = await LocateItsUpstreamFailureTool(
            topology=self.topology, prometheus_url=self.prometheus_url, transport=self.transport
        ).safe_execute(node_id=node_id)
        assessment = {"available": result.status == "success", **(result.data or {})}
        return render_its_node(self._row(live, node_id), assessment)

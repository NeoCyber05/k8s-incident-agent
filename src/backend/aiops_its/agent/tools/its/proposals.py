"""Proposal-only field action tools. They never invoke an executor.

Remote device actions are refused when they cannot help: a PoE reset or
reboot is pointless while the device's switch, cabinet power or uplink is
down, and harmful on a healthy device. Faults that need hands in the field
(power, cooling, fibre, lens) go to ``its_create_field_work_order`` instead.
"""

from __future__ import annotations

from typing import Any, ClassVar, Literal

import httpx
from pydantic import Field

from aiops_its.actions.domain import ActionProposalSource, TargetRef
from aiops_its.actions.executors.its import FIELD_ACTION_BY_NAME, FIELD_CLUSTER, action_allowed, target_kind_for
from aiops_its.agent.tools.base import ToolResult
from aiops_its.agent.tools.its.base import NODE_ID_FIELD, ItsLiveTool, StrictArgs, logger
from aiops_its.its.evidence import most_upstream_failure
from aiops_its.its.topology import Topology, TopologyNode

_REASON_FIELD = Field(
    default="proposed by operations assistant",
    min_length=1,
    max_length=512,
    description="Why this action should fix the fault, citing the observed failure.",
)


class ItsDeviceActionArgs(StrictArgs):
    device_id: str = NODE_ID_FIELD
    reason: str = _REASON_FIELD


class ItsWorkOrderArgs(StrictArgs):
    node_id: str = NODE_ID_FIELD
    category: Literal["power", "cooling", "network", "device_hardware", "optics", "other"] = Field(
        description="power: mains/UPS; cooling: fan/overheating; network: switch/uplink/fibre; "
        "device_hardware: camera or sensor fault; optics: lens dirty or degraded.",
    )
    priority: Literal["P1", "P2", "P3"] = Field(
        description="P1: devices offline now; P2: degraded or failure forecast within hours; P3: preventive.",
    )
    summary: str = Field(
        min_length=1,
        max_length=512,
        description="What the crew must check or fix, with the observed evidence (values, times).",
    )


def _refusal(error: str, summary: str) -> ToolResult:
    return ToolResult(status="error", summary=summary, error=error)


class _ItsProposalTool(ItsLiveTool):
    """Creates an approval request for one field action against one topology node."""

    mode = "write"
    action_name: ClassVar[str]

    def __init__(
        self,
        action_service: Any,
        *,
        topology: Topology | None = None,
        prometheus_url: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        super().__init__(topology=topology, prometheus_url=prometheus_url, transport=transport)
        self.action_service = action_service

    async def _propose(
        self,
        node: TopologyNode,
        *,
        arguments: dict[str, Any],
        reason: str,
        blast_radius: str,
        preconditions: dict[str, Any],
    ) -> ToolResult:
        request = await self.action_service.propose(
            action_name=self.action_name,
            action_version="1",
            target=TargetRef(
                cluster=FIELD_CLUSTER,
                namespace=node.site_id,
                resource_kind=target_kind_for(node),
                resource_name=node.id,
            ),
            arguments=arguments,
            source=ActionProposalSource.ASSISTANT_CONVERSATION,
            reason=reason,
            blast_radius=blast_radius,
            preconditions=preconditions,
        )
        return ToolResult(
            status="awaiting_approval",
            summary="Approval required",
            data={
                "action_id": request.id,
                "state": request.state.value,
                "fingerprint": request.fingerprint,
                "name": request.action_name,
            },
        )


class _ProposeItsDeviceActionTool(_ItsProposalTool):
    args_schema = ItsDeviceActionArgs

    async def execute(self, **kwargs: Any) -> ToolResult:
        device_id: str = kwargs["device_id"]
        node = self.topology.get(device_id)
        if node is None or node.kind != "device":
            return _refusal("NotAFieldDevice", f"{device_id} is not an ITS field device.")
        field_action = FIELD_ACTION_BY_NAME[self.action_name]
        if not action_allowed(node, field_action):
            spec = node.type_spec
            allowed = ", ".join(spec.allowed_actions) if spec and spec.allowed_actions else "none"
            return _refusal(
                "ActionNotAllowed",
                f"{self.action_name} is not allowed for {node.id} ({node.device_type}); allowed field actions: {allowed}. "
                "Propose its_create_field_work_order instead if a remote action cannot help.",
            )

        field_state, refusal = await self._assess(node)
        if refusal is not None:
            return refusal
        return await self._propose(
            node,
            arguments={"device_id": node.id},
            reason=kwargs["reason"],
            blast_radius=self._blast_radius(node),
            preconditions={"field_state": field_state},
        )

    async def _assess(self, node: TopologyNode) -> tuple[str, ToolResult | None]:
        """Observed device state, plus a refusal when the action cannot help.

        Missing telemetry does not block the proposal: a human approves it, and
        the recorded ``field_state`` tells them the check was not possible.
        """
        try:
            live = await self._live_state(node.site_id)
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning(f"ITS live state query failed before proposing {self.action_name}: {exc}")
            return "unavailable", None

        failure = most_upstream_failure(self.topology, node.id, live)
        if failure is not None and failure[0] != node.id:
            root_id, reason = failure
            return "upstream_failure", _refusal(
                "UpstreamFailure",
                f"Not proposing {self.action_name} for {node.id}: its upstream dependency {root_id} has failed "
                f"({reason}). A device action cannot help; propose its_create_field_work_order for {root_id}.",
            )

        health, _ = live.health(self.topology, node.id)
        if health == "online":
            return "device_online", _refusal(
                "DeviceHealthy", f"Not proposing {self.action_name} for {node.id}: the device is online and healthy."
            )
        return {"offline": "device_offline", "unknown": "no_telemetry"}.get(health, "device_degraded"), None

    @staticmethod
    def _blast_radius(node: TopologyNode) -> str:
        port = node.attributes.get("switch_port")
        location = f"{node.parents[0]} port {port}" if node.parents and port else node.site_id
        return f"{node.id} only ({node.site_id}, {location})"


class ProposeItsPoeResetTool(_ProposeItsDeviceActionTool):
    name = "its_reset_poe_port"
    action_name = "its_reset_poe_port"
    description = (
        "Propose power-cycling the switch PoE port of one field device (about 1 minute outage). First choice "
        "for a device that is unreachable while its switch, cabinet and uplink are healthy. Creates an "
        "approval request; refused when an upstream dependency failed or the device is healthy."
    )


class ProposeItsRebootTool(_ProposeItsDeviceActionTool):
    name = "its_reboot_device"
    action_name = "its_reboot_device"
    description = (
        "Propose rebooting one field device whose type allows it; its data is lost while it "
        "restarts. Use when a PoE reset did not help or the device is degraded but reachable. Creates an "
        "approval request; refused when an upstream dependency failed or the device is healthy."
    )


class ProposeItsWorkOrderTool(_ItsProposalTool):
    name = "its_create_field_work_order"
    action_name = "its_create_field_work_order"
    description = (
        "Propose dispatching a field crew with a maintenance work order for one cabinet, switch, uplink or "
        "device. Use for faults no remote action can fix (mains/UPS, fan or overheating, fibre cut, dead "
        "hardware, dirty or degraded lens) and for failure forecasts. Creates an approval request."
    )
    args_schema = ItsWorkOrderArgs

    async def execute(self, **kwargs: Any) -> ToolResult:
        node_id: str = kwargs["node_id"]
        node = self.topology.get(node_id)
        if node is None or target_kind_for(node) is None:
            return _refusal(
                "NotAFieldNode", f"{node_id} is not an ITS cabinet, switch, uplink or device; name one field node."
            )
        affected = self.topology.blast_radius(node.id).devices
        return await self._propose(
            node,
            arguments={
                "node_id": node.id,
                "category": kwargs["category"],
                "priority": kwargs["priority"],
                "summary": kwargs["summary"],
            },
            reason=kwargs["summary"],
            blast_radius=f"No field change on approval; the fault affects {len(affected)} device(s) at {node.site_id}",
            preconditions={"priority": kwargs["priority"]},
        )

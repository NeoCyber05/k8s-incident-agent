"""ITS field executor: PoE port reset, device reboot and field work orders.

Targets are ``TargetRef(cluster="its-field", namespace=<site>,
resource_kind=<kind>, resource_name=<node_id>)`` where the kind follows the
topology node (see ``target_kind_for``). The executor re-checks the target
against the field topology before acting, so an allowlisted site cannot be
used to act on a node elsewhere.
"""

from __future__ import annotations

from typing import Any

from aiops_its.actions.executors.base import (
    ExecutorError,
    ExecutorRejected,
    ExecutorRequest,
    ExecutorResult,
    redact_executor_output,
)

FIELD_CLUSTER = "its-field"
FIELD_ACTION_BY_NAME = {
    "its_reset_poe_port": "reset_poe_port",
    "its_reboot_device": "reboot_device",
}
WORK_ORDER_ACTION = "its_create_field_work_order"
KIND_BY_DEVICE_TYPE = {"camera": "Camera", "sensor": "Sensor", "controller": "Controller"}
KIND_BY_NODE_KIND = {"cabinet": "Cabinet", "switch": "Switch", "uplink": "Uplink"}


def target_kind_for(node: Any) -> str | None:
    """Action target ``resource_kind`` of a topology node (``None`` for sites)."""
    if node.kind == "device":
        return KIND_BY_DEVICE_TYPE.get(node.device_type or "")
    return KIND_BY_NODE_KIND.get(node.kind)


class ItsFieldActionExecutor:
    def __init__(self, client: Any, topology: Any | None = None) -> None:
        self.client = client
        if topology is None:
            from aiops_its.its.topology import load_configured_topology

            topology = load_configured_topology()
        self.topology = topology

    async def execute(self, request: ExecutorRequest) -> ExecutorResult:
        if request.action_name == WORK_ORDER_ACTION:
            return await self._create_work_order(request)
        field_action = FIELD_ACTION_BY_NAME.get(request.action_name)
        if field_action is None:
            raise ExecutorRejected(f"unsupported its action {request.action_name!r}")
        return await self._device_action(request, field_action)

    async def _device_action(self, request: ExecutorRequest, field_action: str) -> ExecutorResult:
        device_id = str(request.arguments.get("device_id") or "")
        node = self._resolve_target(request, device_id, label="device")
        if node.kind != "device":
            raise ExecutorRejected(f"device {device_id!r} is not in the ITS topology")
        try:
            payload = await self.client.device_action(device_id, field_action)
        except Exception as exc:
            raise ExecutorError(f"field action {field_action} failed for {device_id}") from exc
        return ExecutorResult(
            changed=True,
            identity={"kind": request.target.resource_kind, "name": device_id, "namespace": node.site_id},
            changed_fields={"action": field_action, "switch_port": str(node.attributes.get("switch_port", ""))},
            output=_as_output(payload),
        )

    async def _create_work_order(self, request: ExecutorRequest) -> ExecutorResult:
        node_id = str(request.arguments.get("node_id") or "")
        node = self._resolve_target(request, node_id, label="node")
        try:
            payload = await self.client.create_work_order(
                node_id,
                category=str(request.arguments["category"]),
                priority=str(request.arguments["priority"]),
                summary=str(request.arguments["summary"]),
            )
        except Exception as exc:
            raise ExecutorError(f"work order creation failed for {node_id}") from exc
        output = _as_output(payload)
        return ExecutorResult(
            changed=True,
            identity={"kind": request.target.resource_kind, "name": node_id, "namespace": node.site_id},
            changed_fields={"action": "create_work_order", "work_order_id": str(output.get("work_order_id", ""))},
            output=output,
        )

    def _resolve_target(self, request: ExecutorRequest, node_id: str, *, label: str) -> Any:
        """Topology node named by the arguments, after checking the target points at it."""
        target = request.target
        if target is None or target.resource_name != node_id:
            raise ExecutorRejected(f"target resource_name must equal arguments.{label}_id")
        node = self.topology.get(node_id)
        if node is None or target_kind_for(node) is None:
            raise ExecutorRejected(f"{label} {node_id!r} is not in the ITS topology")
        if target.namespace != node.site_id:
            raise ExecutorRejected(f"target namespace does not match the {label} site")
        if target_kind_for(node) != target.resource_kind:
            raise ExecutorRejected(f"target resource_kind does not match the {label} type")
        return node


def _as_output(payload: Any) -> dict[str, Any]:
    output = redact_executor_output(payload or {})
    return output if isinstance(output, dict) else {"result": output}

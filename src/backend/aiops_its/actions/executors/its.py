"""ITS field-device executor: PoE port reset and device reboot.

Targets are ``TargetRef(cluster="its-field", namespace=<site>,
resource_kind=Camera|Sensor|Controller, resource_name=<device_id>)``. The
executor re-checks the target against the field topology before touching a
device, so an allowlisted site cannot be used to act on a device elsewhere.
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

_FIELD_ACTION_BY_NAME = {
    "its_reset_poe_port": "reset_poe_port",
    "its_reboot_device": "reboot_device",
}
_KIND_BY_DEVICE_TYPE = {"camera": "Camera", "sensor": "Sensor", "controller": "Controller"}


class ItsFieldActionExecutor:
    def __init__(self, client: Any, topology: Any | None = None) -> None:
        self.client = client
        if topology is None:
            from aiops_its.its.topology import load_configured_topology

            topology = load_configured_topology()
        self.topology = topology

    async def execute(self, request: ExecutorRequest) -> ExecutorResult:
        field_action = _FIELD_ACTION_BY_NAME.get(request.action_name)
        if field_action is None:
            raise ExecutorRejected(f"unsupported its action {request.action_name!r}")
        device_id = str(request.arguments.get("device_id") or "")
        target = request.target
        if target is None or target.resource_name != device_id:
            raise ExecutorRejected("target resource_name must equal arguments.device_id")
        node = self.topology.get(device_id)
        if node is None or node.kind != "device":
            raise ExecutorRejected(f"device {device_id!r} is not in the ITS topology")
        if target.namespace != node.site_id:
            raise ExecutorRejected("target namespace does not match the device site")
        if _KIND_BY_DEVICE_TYPE.get(node.device_type or "") != target.resource_kind:
            raise ExecutorRejected("target resource_kind does not match the device type")
        try:
            payload = await self.client.device_action(device_id, field_action)
        except Exception as exc:
            raise ExecutorError(f"field action {field_action} failed for {device_id}") from exc
        output = redact_executor_output(payload or {})
        return ExecutorResult(
            changed=True,
            identity={"kind": target.resource_kind, "name": device_id, "namespace": node.site_id},
            changed_fields={"action": field_action, "switch_port": str(node.attributes.get("switch_port", ""))},
            output=output if isinstance(output, dict) else {"result": output},
        )

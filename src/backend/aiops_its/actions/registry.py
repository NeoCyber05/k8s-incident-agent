"""Versioned action catalogue and strict argument schemas."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from aiops_its.actions.domain import ActionDefinition, ActionMode, ActionRisk


class _StrictArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class RestartWorkloadArgs(_StrictArgs):
    workload_kind: Literal["Deployment", "StatefulSet"] | None = None


class ScaleWorkloadArgs(_StrictArgs):
    replicas: int = Field(ge=0, le=200)


class RolloutUndoArgs(_StrictArgs):
    workload_kind: Literal["Deployment", "StatefulSet"] | None = None


class PatchWorkloadImageArgs(_StrictArgs):
    image: str = Field(min_length=1, max_length=512)


class PatchServiceTargetPortArgs(_StrictArgs):
    port: int = Field(ge=1, le=65535)


class PatchConfigValueArgs(_StrictArgs):
    key: str = Field(min_length=1, max_length=253)
    value: str = Field(min_length=1, max_length=512)


class DeleteFailedPodArgs(_StrictArgs):
    pod_name: str | None = Field(default=None, min_length=1, max_length=253)


class StartLabRunArgs(_StrictArgs):
    suite_id: str = Field(default="aiopslab", min_length=1, max_length=128)
    scenario_id: str = Field(min_length=1, max_length=128)
    problem_id: str | None = Field(default=None, min_length=1, max_length=128)
    application_id: str | None = Field(default=None, min_length=1, max_length=128)
    lab_run_id: str | None = Field(default=None, min_length=1, max_length=128)
    target_generation: int | None = Field(default=None, ge=1)


class RecoverLabRunArgs(_StrictArgs):
    runtime_run_id: str | None = Field(default=None, min_length=1, max_length=128)
    lab_run_id: str | None = Field(default=None, min_length=1, max_length=128)


class CancelLabRunArgs(_StrictArgs):
    runtime_run_id: str | None = Field(default=None, min_length=1, max_length=128)
    lab_run_id: str | None = Field(default=None, min_length=1, max_length=128)


class ExecuteLabShellArgs(_StrictArgs):
    command: str = Field(min_length=1, max_length=4096)
    timeout_seconds: int | None = Field(default=None, ge=1, le=120)


class SubmitDetectionArgs(_StrictArgs):
    value: Literal["Yes", "No"]


class SubmitLocalizationArgs(_StrictArgs):
    components: list[str] = Field(min_length=1, max_length=100)


class SubmitAnalysisArgs(_StrictArgs):
    system_level: Literal[
        "Hardware", "Operating System", "Virtualization", "Application"
    ]
    fault_type: Literal[
        "Misconfiguration",
        "Code Defect",
        "Authentication Issue",
        "Network/Storage Issue",
        "Operation Error",
        "Dependency Problem",
    ]


class SubmitMitigationArgs(_StrictArgs):
    pass


_ITS_NODE_ID = r"^[A-Za-z0-9][A-Za-z0-9_.-]*$"


class ItsDeviceActionArgs(_StrictArgs):
    device_id: str = Field(min_length=1, max_length=64, pattern=_ITS_NODE_ID)


class ItsWorkOrderArgs(_StrictArgs):
    node_id: str = Field(min_length=1, max_length=64, pattern=_ITS_NODE_ID)
    category: Literal["power", "cooling", "network", "device_hardware", "optics", "other"]
    priority: Literal["P1", "P2", "P3"]
    summary: str = Field(min_length=1, max_length=512)


class ActionNotRegistered(KeyError):
    """Raised when an action name or version is not registered."""


class ActionRegistry:
    def __init__(self) -> None:
        self._items: dict[tuple[str, str], ActionDefinition] = {}
        self._versions: dict[str, list[str]] = {}

    def register(self, definition: ActionDefinition) -> None:
        key = (definition.name, definition.version)
        if key in self._items:
            raise ValueError(
                f"duplicate action registration for {definition.name!r} "
                f"version {definition.version!r}"
            )
        self._items[key] = definition
        self._versions.setdefault(definition.name, []).append(definition.version)

    def get(self, name: str, version: str | None = None) -> ActionDefinition:
        versions = self._versions.get(name)
        if not versions:
            raise ActionNotRegistered(f"action {name!r} is not registered")
        selected = versions[-1] if version is None else version
        try:
            return self._items[(name, selected)]
        except KeyError:
            raise ActionNotRegistered(
                f"action {name!r} version {selected!r} is not registered"
            ) from None

    def list(self, mode: ActionMode | None = None) -> list[ActionDefinition]:
        items = list(self._items.values())
        if mode is None:
            return items
        return [item for item in items if item.mode is mode]


def _write(
    *,
    name: str,
    arguments_schema: type[BaseModel],
    risk: ActionRisk,
    risk_explanation: str,
    executor_kind: str,
    required_capability: str,
    verification_kind: str,
    target_constraints: dict[str, Any] | None = None,
    preconditions: dict[str, Any] | None = None,
    rollback_action: str | None = None,
) -> ActionDefinition:
    return ActionDefinition(
        name=name,
        version="1",
        arguments_schema=arguments_schema,
        mode=ActionMode.WRITE,
        risk=risk,
        risk_explanation=risk_explanation,
        executor_kind=executor_kind,
        required_capability=required_capability,
        target_constraints=target_constraints or {},
        required_authorization_scope=f"actions:execute:{name}",
        preconditions=preconditions or {},
        verification={"kind": verification_kind},
        rollback_action=rollback_action,
    )


_WORKLOAD_KINDS = {"resource_kinds": ["Deployment", "StatefulSet"]}
_ITS_DEVICE_KINDS = {"resource_kinds": ["Camera", "Sensor", "Controller", "FieldDevice"]}
_ITS_FIELD_NODE_KINDS = {
    "resource_kinds": ["Cabinet", "Switch", "Uplink", "Camera", "Sensor", "Controller", "FieldDevice"]
}


def build_default_action_registry() -> ActionRegistry:
    registry = ActionRegistry()
    for definition in (
        _write(
            name="restart_workload",
            arguments_schema=RestartWorkloadArgs,
            risk=ActionRisk.MEDIUM,
            risk_explanation="Restarts running pods and briefly interrupts in-flight traffic.",
            executor_kind="kubernetes",
            required_capability="kubernetes.apps.patch",
            verification_kind="rollout_status",
            target_constraints=_WORKLOAD_KINDS,
            preconditions={"resource_version": True},
        ),
        _write(
            name="scale_workload",
            arguments_schema=ScaleWorkloadArgs,
            risk=ActionRisk.MEDIUM,
            risk_explanation="Changing replica count affects capacity and availability.",
            executor_kind="kubernetes",
            required_capability="kubernetes.apps.patch",
            verification_kind="replica_count",
            target_constraints=_WORKLOAD_KINDS,
            preconditions={"resource_version": True},
            rollback_action="scale_workload",
        ),
        _write(
            name="rollout_undo",
            arguments_schema=RolloutUndoArgs,
            risk=ActionRisk.MEDIUM,
            risk_explanation="Reverts the workload to a previous replica set and may change running code.",
            executor_kind="kubernetes",
            required_capability="kubernetes.apps.patch",
            verification_kind="rollout_status",
            target_constraints=_WORKLOAD_KINDS,
            preconditions={"resource_version": True},
        ),
        _write(
            name="patch_workload_image",
            arguments_schema=PatchWorkloadImageArgs,
            risk=ActionRisk.HIGH,
            risk_explanation="Replaces the running container image and rolls out new process code.",
            executor_kind="kubernetes",
            required_capability="kubernetes.apps.patch",
            verification_kind="container_image",
            target_constraints=_WORKLOAD_KINDS,
            preconditions={"resource_version": True},
            rollback_action="patch_workload_image",
        ),
        _write(
            name="patch_service_target_port",
            arguments_schema=PatchServiceTargetPortArgs,
            risk=ActionRisk.HIGH,
            risk_explanation="Changes service routing and can disconnect live traffic.",
            executor_kind="kubernetes",
            required_capability="kubernetes.core.patch",
            verification_kind="service_port",
            target_constraints={"resource_kinds": ["Service"]},
            preconditions={"resource_version": True},
            rollback_action="patch_service_target_port",
        ),
        _write(
            name="patch_config_value",
            arguments_schema=PatchConfigValueArgs,
            risk=ActionRisk.HIGH,
            risk_explanation="Mutates configuration consumed by workloads and can change runtime behavior.",
            executor_kind="kubernetes",
            required_capability="kubernetes.core.patch",
            verification_kind="config_value",
            target_constraints={"resource_kinds": ["ConfigMap"]},
            preconditions={"resource_version": True},
            rollback_action="patch_config_value",
        ),
        _write(
            name="delete_failed_pod",
            arguments_schema=DeleteFailedPodArgs,
            risk=ActionRisk.LOW,
            risk_explanation="Deletes a pod that is already failed so the controller can recreate it.",
            executor_kind="kubernetes",
            required_capability="kubernetes.core.delete",
            verification_kind="pod_absent",
            target_constraints={"resource_kinds": ["Pod"]},
            preconditions={"failed_phase": True},
        ),
        _write(
            name="start_lab_run",
            arguments_schema=StartLabRunArgs,
            risk=ActionRisk.LOW,
            risk_explanation="Starts a configured benchmark run against the bound session namespace.",
            executor_kind="aiopslab",
            required_capability="aiopslab.runtime.start",
            verification_kind="lab_run_state",
        ),
        _write(
            name="recover_lab_run",
            arguments_schema=RecoverLabRunArgs,
            risk=ActionRisk.MEDIUM,
            risk_explanation="Restores a bound benchmark run after a fault injection or failure.",
            executor_kind="aiopslab",
            required_capability="aiopslab.runtime.recover",
            verification_kind="lab_run_state",
        ),
        _write(
            name="cancel_lab_run",
            arguments_schema=CancelLabRunArgs,
            risk=ActionRisk.MEDIUM,
            risk_explanation="Stops an in-progress benchmark run and releases session resources.",
            executor_kind="aiopslab",
            required_capability="aiopslab.runtime.cancel",
            verification_kind="lab_run_state",
        ),
        _write(
            name="execute_lab_shell",
            arguments_schema=ExecuteLabShellArgs,
            risk=ActionRisk.HIGH,
            risk_explanation="Runs a parser-constrained command inside the bound benchmark session.",
            executor_kind="aiopslab",
            required_capability="aiopslab.runtime.shell",
            verification_kind="command_output",
        ),
        _write(
            name="submit_benchmark_detection",
            arguments_schema=SubmitDetectionArgs,
            risk=ActionRisk.MEDIUM,
            risk_explanation="Ends the detection assessment with a Yes/No decision.",
            executor_kind="aiopslab",
            required_capability="aiopslab.runtime.submit",
            verification_kind="benchmark_submission",
        ),
        _write(
            name="submit_benchmark_localization",
            arguments_schema=SubmitLocalizationArgs,
            risk=ActionRisk.MEDIUM,
            risk_explanation="Ends the localization assessment with a bounded component list.",
            executor_kind="aiopslab",
            required_capability="aiopslab.runtime.submit",
            verification_kind="benchmark_submission",
        ),
        _write(
            name="submit_benchmark_analysis",
            arguments_schema=SubmitAnalysisArgs,
            risk=ActionRisk.MEDIUM,
            risk_explanation="Ends the analysis assessment with enumerated taxonomy values.",
            executor_kind="aiopslab",
            required_capability="aiopslab.runtime.submit",
            verification_kind="benchmark_submission",
        ),
        _write(
            name="submit_benchmark_mitigation",
            arguments_schema=SubmitMitigationArgs,
            risk=ActionRisk.MEDIUM,
            risk_explanation="Ends the mitigation assessment after observed verification.",
            executor_kind="aiopslab",
            required_capability="aiopslab.runtime.submit",
            verification_kind="benchmark_submission",
        ),
        _write(
            name="its_reset_poe_port",
            arguments_schema=ItsDeviceActionArgs,
            risk=ActionRisk.LOW,
            risk_explanation="Power-cycles one switch PoE port; the attached field device reboots (about 1 minute outage).",
            executor_kind="its",
            required_capability="its.field.poe_reset",
            verification_kind="its_device_up",
            target_constraints=_ITS_DEVICE_KINDS,
        ),
        _write(
            name="its_reboot_device",
            arguments_schema=ItsDeviceActionArgs,
            risk=ActionRisk.MEDIUM,
            risk_explanation="Reboots a field camera or sensor; its video or counting data is lost while it restarts.",
            executor_kind="its",
            required_capability="its.field.reboot",
            verification_kind="its_device_up",
            target_constraints=_ITS_DEVICE_KINDS,
        ),
        _write(
            name="its_create_field_work_order",
            arguments_schema=ItsWorkOrderArgs,
            risk=ActionRisk.LOW,
            risk_explanation="Opens a field maintenance work order; nothing in the field changes until a crew is dispatched.",
            executor_kind="its",
            required_capability="its.field.work_order",
            verification_kind="its_work_order_created",
            target_constraints=_ITS_FIELD_NODE_KINDS,
        ),
    ):
        registry.register(definition)
    return registry

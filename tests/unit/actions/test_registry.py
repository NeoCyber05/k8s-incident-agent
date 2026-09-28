from __future__ import annotations

from pydantic import ValidationError
import pytest

from aiops_its.actions.domain import ActionMode, ActionRisk
from aiops_its.actions.registry import ActionRegistry, build_default_action_registry

EXPECTED_WRITES = {
    "restart_workload",
    "scale_workload",
    "rollout_undo",
    "patch_workload_image",
    "patch_service_target_port",
    "patch_config_value",
    "delete_failed_pod",
    "start_lab_run",
    "recover_lab_run",
    "cancel_lab_run",
    "execute_lab_shell",
    "submit_benchmark_detection",
    "submit_benchmark_localization",
    "submit_benchmark_analysis",
    "submit_benchmark_mitigation",
    "its_reset_poe_port",
    "its_reboot_device",
    "its_create_field_work_order",
}


def test_default_registry_contains_all_versioned_write_actions():
    registry = build_default_action_registry()
    assert {item.name for item in registry.list(ActionMode.WRITE)} == EXPECTED_WRITES
    assert all(item.version == "1" for item in registry.list(ActionMode.WRITE))


def test_scale_schema_rejects_extra_and_out_of_range_values():
    definition = build_default_action_registry().get("scale_workload")
    with pytest.raises(ValidationError):
        definition.arguments_schema.model_validate({"replicas": 1001, "command": "whoami"})


def test_scale_schema_accepts_bounded_replicas():
    schema = build_default_action_registry().get("scale_workload").arguments_schema
    assert schema.model_validate({"replicas": 0}).replicas == 0
    assert schema.model_validate({"replicas": 200}).replicas == 200
    with pytest.raises(ValidationError):
        schema.model_validate({"replicas": -1})
    with pytest.raises(ValidationError):
        schema.model_validate({"replicas": 201})
    with pytest.raises(ValidationError):
        schema.model_validate({"replicas": 3, "command": "whoami"})


def test_get_returns_version_1_when_version_omitted():
    definition = build_default_action_registry().get("scale_workload")
    assert definition.name == "scale_workload"
    assert definition.version == "1"
    same = build_default_action_registry().get("scale_workload", "1")
    assert same.name == definition.name
    assert same.version == definition.version


def test_get_unknown_name_or_version_raises():
    registry = build_default_action_registry()
    with pytest.raises(KeyError):
        registry.get("not_an_action")
    with pytest.raises(KeyError):
        registry.get("scale_workload", "99")


def test_register_rejects_duplicate_name_and_version():
    registry = ActionRegistry()
    definition = build_default_action_registry().get("scale_workload")
    registry.register(definition)
    with pytest.raises(ValueError, match="duplicate"):
        registry.register(definition)


def test_every_write_schema_is_strict_and_forbids_extras():
    registry = build_default_action_registry()
    for definition in registry.list(ActionMode.WRITE):
        config = definition.arguments_schema.model_config
        assert config.get("extra") == "forbid"
        assert config.get("strict") is True


def test_every_write_action_has_execute_scope_and_verification_kind():
    registry = build_default_action_registry()
    for definition in registry.list(ActionMode.WRITE):
        assert definition.mode is ActionMode.WRITE
        assert definition.version == "1"
        assert definition.required_authorization_scope == f"actions:execute:{definition.name}"
        assert definition.risk_explanation.strip()
        kind = definition.verification.get("kind")
        assert isinstance(kind, str) and kind.strip()
        assert definition.risk in {ActionRisk.LOW, ActionRisk.MEDIUM, ActionRisk.HIGH}


def test_execute_lab_shell_is_high_risk():
    definition = build_default_action_registry().get("execute_lab_shell")
    assert definition.risk is ActionRisk.HIGH


def test_timeout_image_port_and_config_bounds():
    registry = build_default_action_registry()
    shell = registry.get("execute_lab_shell").arguments_schema
    shell.model_validate({"command": "kubectl get pods -n payments"})
    shell.model_validate({"command": "kubectl get pods -n payments", "timeout_seconds": 1})
    shell.model_validate({"command": "kubectl get pods -n payments", "timeout_seconds": 120})
    with pytest.raises(ValidationError):
        shell.model_validate({"command": ""})
    with pytest.raises(ValidationError):
        shell.model_validate({"command": "kubectl get pods", "timeout_seconds": 0})
    with pytest.raises(ValidationError):
        shell.model_validate({"command": "kubectl get pods", "timeout_seconds": 121})

    image = registry.get("patch_workload_image").arguments_schema
    image.model_validate({"image": "a"})
    image.model_validate({"image": "n" * 512})
    with pytest.raises(ValidationError):
        image.model_validate({"image": ""})
    with pytest.raises(ValidationError):
        image.model_validate({"image": "n" * 513})

    port = registry.get("patch_service_target_port").arguments_schema
    port.model_validate({"port": 1})
    port.model_validate({"port": 65535})
    with pytest.raises(ValidationError):
        port.model_validate({"port": 0})
    with pytest.raises(ValidationError):
        port.model_validate({"port": 65536})

    config = registry.get("patch_config_value").arguments_schema
    config.model_validate({"key": "LOG_LEVEL", "value": "info"})
    config.model_validate({"key": "k", "value": "v" * 512})
    with pytest.raises(ValidationError):
        config.model_validate({"key": "k", "value": ""})
    with pytest.raises(ValidationError):
        config.model_validate({"key": "k", "value": "v" * 513})


def test_benchmark_submission_schemas():
    registry = build_default_action_registry()
    detection = registry.get("submit_benchmark_detection").arguments_schema
    detection.model_validate({"value": "Yes"})
    detection.model_validate({"value": "No"})
    with pytest.raises(ValidationError):
        detection.model_validate({"value": "yes"})
    with pytest.raises(ValidationError):
        detection.model_validate({"value": "true"})

    localization = registry.get("submit_benchmark_localization").arguments_schema
    localization.model_validate({"components": ["geo"]})
    localization.model_validate({"components": [f"c{i}" for i in range(100)]})
    with pytest.raises(ValidationError):
        localization.model_validate({"components": []})
    with pytest.raises(ValidationError):
        localization.model_validate({"components": [f"c{i}" for i in range(101)]})

    analysis = registry.get("submit_benchmark_analysis").arguments_schema
    analysis.model_validate(
        {
            "system_level": "Application",
            "fault_type": "Misconfiguration",
        }
    )
    with pytest.raises(ValidationError):
        analysis.model_validate(
            {"system_level": "App", "fault_type": "Misconfiguration"}
        )
    with pytest.raises(ValidationError):
        analysis.model_validate(
            {"system_level": "Application", "fault_type": "Bug"}
        )

    mitigation = registry.get("submit_benchmark_mitigation").arguments_schema
    mitigation.model_validate({})
    with pytest.raises(ValidationError):
        mitigation.model_validate({"note": "done"})

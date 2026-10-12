"""Catalog contracts for cloud + IoT lab scenarios and shared DTOs.

Covers Task 1 of the company-simulation-demo plan: extending `LabScenario`
with `domain`/`runtime_kind`/`target_ref`/`explanation`/`expected_alert_names`/
`simulator_scenario` while keeping the existing checked-in aiopslab catalog
unchanged, and defining the shared contract DTOs other tasks depend on.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from aiops_its.lab.catalog import LabCatalog, LabCatalogConfigurationError
from aiops_its.lab.domain import (
    CheckResult,
    LabScenario,
    ObservationSnapshot,
    ObservedSample,
    ProgressEvent,
    ReadinessResult,
    RuntimeReceipt,
    ScenarioExplanation,
    TargetRef,
)
from aiops_its.lab.runner import load_configured_lab_catalog


def _write_yaml(path: Path, document: object) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")
    return path


def _log_profiles(tmp_path: Path) -> Path:
    return _write_yaml(
        tmp_path / "log_profiles.yaml",
        {
            "profiles": [
                {
                    "log_type": "raw_text",
                    "parser": "raw",
                    "field_mapping": {},
                    "query_templates": {
                        "error_logs": '{log_type="{log_type}"} | line_format `{{ __line__ }}` |~ "error"'
                    },
                },
                {
                    "log_type": "application_json",
                    "parser": "json",
                    "field_mapping": {"message": "message"},
                    "query_templates": {
                        "error_logs": '{log_type="{log_type}"} | json |~ "error"'
                    },
                },
            ]
        },
    )


def _public_metadata(**overrides: object) -> dict:
    data = {
        "name": "scenario scenario",
        "application": "Shop",
        "problem_id": "scenario-detection-1",
        "service": "checkout",
        "environment": "production",
        "severity": "critical",
        "description": "Checkout requests return errors.",
        "fault_type": "request_failure",
        "phase": "Detection / RCA",
    }
    data.update(overrides)
    return data


def _cloud_fixture_scenario(**overrides: object) -> dict:
    data = {
        "suite_id": "suite",
        "scenario_id": "scenario",
        "public_metadata": _public_metadata(),
        "execution_mode": "fixture",
        "signal_family": "metrics_and_logs",
        "log_type": "application_json",
        "fixture_observations": {
            "metrics": [{"name": "request_error_ratio", "value": 0.82}],
            "logs": [{"message": "request returned status 500"}],
        },
        "expected_root_cause": "database endpoint is incorrect",
    }
    data.update(overrides)
    return data


def _iot_telemetry_scenario(**overrides: object) -> dict:
    data = {
        "suite_id": "iot-suite",
        "scenario_id": "device-offline",
        "public_metadata": _public_metadata(
            application="Field Cabinet A1", service="cabinet-a1"
        ),
        "execution_mode": "telemetry",
        "signal_family": "metrics_and_logs",
        "domain": "iot",
        "runtime_kind": "its_simulator",
        "target_ref": {"kind": "device", "node_id": "device-7"},
        "simulator_scenario": "device_power_loss",
        "expected_alert_names": ("device_offline",),
        "expected_root_cause": "device power supply failed",
    }
    data.update(overrides)
    return data


# ---------------------------------------------------------------------------
# Existing aiopslab catalog remains unchanged / cloud by default.
# ---------------------------------------------------------------------------


def test_legacy_catalog_remains_cloud() -> None:
    scenario = load_configured_lab_catalog().get_scenario(
        "aiopslab", "misconfig_app_hotel_res"
    )
    assert scenario.domain == "cloud"
    assert scenario.runtime_kind == "aiopslab"
    assert "expected_root_cause" not in scenario.to_public_dict()


def test_checked_in_aiopslab_suite_still_loads_five_cloud_scenarios() -> None:
    catalog = load_configured_lab_catalog()
    scenarios = catalog.list_scenarios("aiopslab")

    assert len(scenarios) == 5
    assert all(scenario.domain == "cloud" for scenario in scenarios)
    assert all(scenario.runtime_kind == "aiopslab" for scenario in scenarios)


# ---------------------------------------------------------------------------
# New IoT scenario shape.
# ---------------------------------------------------------------------------


def test_iot_scenario_may_omit_application_id() -> None:
    scenario = LabScenario.model_validate(_iot_telemetry_scenario())

    assert scenario.application_id is None
    assert scenario.domain == "iot"
    assert scenario.runtime_kind == "its_simulator"
    assert scenario.target_ref.kind == "device"
    assert scenario.simulator_scenario == "device_power_loss"
    assert scenario.expected_alert_names == ("device_offline",)


def test_iot_telemetry_requires_target_ref() -> None:
    data = _iot_telemetry_scenario()
    del data["target_ref"]

    with pytest.raises(ValidationError, match="target_ref"):
        LabScenario.model_validate(data)


def test_iot_telemetry_requires_simulator_scenario() -> None:
    data = _iot_telemetry_scenario()
    del data["simulator_scenario"]

    with pytest.raises(ValidationError, match="simulator_scenario"):
        LabScenario.model_validate(data)


def test_iot_telemetry_requires_expected_alert_names() -> None:
    data = _iot_telemetry_scenario(expected_alert_names=())

    with pytest.raises(ValidationError, match="expected_alert_names"):
        LabScenario.model_validate(data)


def test_cloud_telemetry_still_requires_application_id() -> None:
    data = _cloud_fixture_scenario(execution_mode="telemetry")
    del data["fixture_observations"]
    del data["log_type"]

    with pytest.raises(ValidationError, match="application_id"):
        LabScenario.model_validate(data)


# ---------------------------------------------------------------------------
# Domain / runtime_kind mismatch rejection.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("domain", "runtime_kind"),
    [("cloud", "its_simulator"), ("iot", "aiopslab")],
)
def test_rejects_domain_runtime_mismatch(domain: str, runtime_kind: str) -> None:
    data = _cloud_fixture_scenario(domain=domain, runtime_kind=runtime_kind)

    with pytest.raises(ValidationError, match="runtime_kind"):
        LabScenario.model_validate(data)


# ---------------------------------------------------------------------------
# TargetRef selector validation.
# ---------------------------------------------------------------------------


def test_device_target_requires_node_id_or_device_type() -> None:
    with pytest.raises(ValidationError, match="device"):
        TargetRef(kind="device")


def test_device_target_accepts_device_type_without_node_id() -> None:
    target = TargetRef(kind="device", device_type="sensor-temp")
    assert target.node_id is None


def test_collector_target_may_omit_node_id() -> None:
    target = TargetRef(kind="collector", site_id="site-1")
    assert target.node_id is None
    assert target.device_type is None


# ---------------------------------------------------------------------------
# Public serialization keeps ground truth private, even with explanation set.
# ---------------------------------------------------------------------------


def _explanation() -> ScenarioExplanation:
    return ScenarioExplanation(
        context="A cabinet cooling fan fails during a heatwave.",
        normal_behavior="Cabinet temperature stays within the normal band.",
        injected_change="The cooling fan is disabled by the simulator.",
        expected_sequence=("temperature rises", "high_temperature alert fires"),
        evidence_to_watch=("cabinet_temperature_celsius",),
        recovery_steps=("restore fan power",),
        success_criteria=("temperature returns to normal band",),
    )


def test_public_serialization_excludes_ground_truth_even_with_explanation(
    tmp_path: Path,
) -> None:
    scenario = LabScenario.model_validate(
        _cloud_fixture_scenario(explanation=_explanation().model_dump())
    )

    public = scenario.to_public_dict()

    assert "expected_root_cause" not in public
    assert "fixture_observations" not in public
    assert "database endpoint is incorrect" not in str(public)
    assert public["explanation"]["context"] == _explanation().context


def test_explanation_is_immutable() -> None:
    explanation = _explanation()
    with pytest.raises(ValidationError):
        explanation.context = "changed"


def test_scenario_explanation_defaults_to_none() -> None:
    scenario = LabScenario.model_validate(_cloud_fixture_scenario())
    assert scenario.explanation is None
    assert "explanation" in scenario.to_public_dict()


def test_catalog_rejects_ground_truth_leaked_into_explanation(tmp_path: Path) -> None:
    document = {
        "suite_id": "suite",
        "name": "suite",
        "description": "Validation fixtures.",
        "scenarios": [_cloud_fixture_scenario(explanation=_explanation().model_dump())],
    }
    document["scenarios"][0]["explanation"]["context"] = "database endpoint is incorrect"
    _write_yaml(tmp_path / "suites" / "suite.yaml", document)

    with pytest.raises(LabCatalogConfigurationError, match="private ground truth"):
        LabCatalog.from_directory(tmp_path / "suites", _log_profiles(tmp_path))


# ---------------------------------------------------------------------------
# YAML duplicate-key checks still apply after the contract changes.
# ---------------------------------------------------------------------------


def test_duplicate_yaml_keys_still_rejected(tmp_path: Path) -> None:
    suites = tmp_path / "suites"
    suites.mkdir(parents=True)
    (suites / "duplicate.yaml").write_text(
        "suite_id: first\nsuite_id: second\nname: Suite\ndescription: Test\nscenarios: []\n",
        encoding="utf-8",
    )

    with pytest.raises(LabCatalogConfigurationError, match="duplicate YAML key 'suite_id'"):
        LabCatalog.from_directory(suites, _log_profiles(tmp_path))


# ---------------------------------------------------------------------------
# Shared contract DTOs required by later tasks (define-and-validate only).
# ---------------------------------------------------------------------------


def test_readiness_result_round_trips() -> None:
    result = ReadinessResult(
        ready=False,
        checks=(CheckResult(key="runtime", met=False, message="runtime offline"),),
    )
    assert result.checks[0].met is False
    with pytest.raises(ValidationError):
        result.ready = True


def test_observation_snapshot_round_trips() -> None:
    snapshot = ObservationSnapshot(
        captured_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
        samples=(
            ObservedSample(
                key="cabinet_temperature_celsius",
                value=41.2,
                observed_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
                source="its_simulator",
                normal=False,
            ),
        ),
        complete=True,
        normal=False,
    )
    assert snapshot.samples[0].value == 41.2


def test_runtime_receipt_round_trips() -> None:
    receipt = RuntimeReceipt(
        run_id="run-1",
        generation="gen-1",
        phase="fault_injection",
        mutation_attempted=True,
        mutation_confirmed=True,
        recovery_confirmed=False,
        fault_started_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
        recovered_at=None,
        sim_seconds=12.5,
        failure_code=None,
    )
    assert receipt.mutation_confirmed is True


def test_progress_event_round_trips() -> None:
    event = ProgressEvent(
        key="device_offline",
        status="observed",
        at=datetime(2026, 1, 1, tzinfo=timezone.utc),
        explanation="Alert fired as expected.",
        evidence_refs=("sample-1",),
    )
    assert event.status == "observed"

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from fastapi.encoders import jsonable_encoder
from pydantic import ValidationError

from k8s_incident_agent.lab.catalog import (
    LabCatalog,
    LabCatalogConfigurationError,
    LabScenarioNotFoundError,
)
from k8s_incident_agent.lab.domain import LabScenario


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


def _suite(suite_id: str, scenario_id: str, *, log_type: str = "application_json") -> dict:
    return {
        "suite_id": suite_id,
        "name": f"{suite_id} suite",
        "description": f"Validation fixtures for {suite_id}.",
        "scenarios": [
            {
                "scenario_id": scenario_id,
                "public_metadata": {
                    "name": f"{scenario_id} scenario",
                    "application": "Shop",
                    "problem_id": f"{scenario_id}-detection-1",
                    "service": "checkout",
                    "environment": "production",
                    "severity": "critical",
                    "description": "Checkout requests return errors.",
                    "fault_type": "request_failure",
                    "phase": "Detection / RCA",
                },
                "execution_mode": "fixture",
                "signal_family": "metrics_and_logs",
                "log_type": log_type,
                "fixture_observations": {
                    "metrics": [{"name": "request_error_ratio", "value": 0.82}],
                    "logs": [{"message": "request returned status 500"}],
                },
                "expected_root_cause": "database endpoint is incorrect",
            }
        ],
    }


def test_domain_model_rejects_unknown_execution_mode() -> None:
    with pytest.raises(ValidationError, match="execution_mode"):
        LabScenario(
            suite_id="suite",
            scenario_id="scenario",
            public_metadata={
                "name": "Scenario",
                "application": "Shop",
                "problem_id": "scenario-detection-1",
                "service": "checkout",
                "environment": "production",
                "severity": "critical",
                "description": "Requests fail.",
                "fault_type": "request_failure",
                "phase": "Detection / RCA",
            },
            execution_mode="simulation",
            signal_family="metrics_and_logs",
            log_type="application_json",
            fixture_observations={
                "metrics": [{"name": "error_ratio", "value": 0.8}],
                "logs": [{"message": "request returned 500"}],
            },
            expected_root_cause="invalid endpoint",
        )


def _domain_scenario(**overrides: object) -> dict:
    scenario = _suite("suite", "scenario")["scenarios"][0]
    scenario["suite_id"] = "suite"
    scenario.update(overrides)
    return scenario


def test_telemetry_scenario_may_omit_fixture_observations_and_log_type() -> None:
    data = _domain_scenario(execution_mode="telemetry", application_id="shop")
    del data["fixture_observations"]
    del data["log_type"]

    scenario = LabScenario.model_validate(data)

    assert scenario.fixture_observations.metrics == ()
    assert scenario.fixture_observations.logs == ()
    assert scenario.log_type is None


def test_metric_only_fixture_may_omit_log_type() -> None:
    data = _domain_scenario(
        fixture_observations={
            "metrics": [{"name": "request_error_ratio", "value": 0.82}],
            "logs": [],
        }
    )
    del data["log_type"]

    assert LabScenario.model_validate(data).log_type is None


def test_log_observations_require_log_type() -> None:
    data = _domain_scenario()
    del data["log_type"]

    with pytest.raises(ValidationError, match="log_type"):
        LabScenario.model_validate(data)


@pytest.mark.parametrize("value", [True, "0.82"])
def test_metric_values_do_not_coerce_bool_or_numeric_strings(value: object) -> None:
    data = _domain_scenario(
        fixture_observations={
            "metrics": [{"name": "request_error_ratio", "value": value}],
            "logs": [],
        }
    )

    with pytest.raises(ValidationError, match="value"):
        LabScenario.model_validate(data)


@pytest.mark.parametrize(
    "override",
    [
        {"expected_root_cause": "   "},
        {"fixture_observations": {"metrics": [], "logs": [{"message": "  "}]}},
    ],
)
def test_required_text_rejects_whitespace_only_values(override: dict) -> None:
    with pytest.raises(ValidationError):
        LabScenario.model_validate(_domain_scenario(**override))


@pytest.mark.parametrize("environment", ["prod west", "prod/us", "x" * 65])
def test_configured_default_environment_must_be_a_bounded_identifier(
    environment: str,
) -> None:
    data = _domain_scenario()
    data["public_metadata"]["environment"] = environment

    with pytest.raises(ValidationError, match="environment"):
        LabScenario.model_validate(data)


def test_checked_in_aiopslab_suite_loads_five_scenarios() -> None:
    repository = Path(__file__).parents[3]
    catalog = LabCatalog.from_directory(
        repository / "config" / "lab" / "suites",
        repository / "config" / "log_profiles.yaml",
    )

    assert len(catalog.list_scenarios("aiopslab")) == 5


def test_discovers_multiple_suites_and_filters_scenarios(tmp_path: Path) -> None:
    suites = tmp_path / "suites"
    _write_yaml(suites / "second.yaml", _suite("second", "scenario-b"))
    _write_yaml(suites / "first.yml", _suite("first", "scenario-a"))

    catalog = LabCatalog.from_directory(suites, _log_profiles(tmp_path))

    assert [suite.suite_id for suite in catalog.list_suites()] == ["first", "second"]
    assert [item.scenario_id for item in catalog.list_scenarios()] == ["scenario-a", "scenario-b"]
    assert [item.scenario_id for item in catalog.list_scenarios("second")] == ["scenario-b"]
    assert catalog.get_scenario("first", "scenario-a").public_metadata.service == "checkout"


def test_rejects_duplicate_scenario_ids_within_a_suite(tmp_path: Path) -> None:
    document = _suite("duplicate-suite", "repeated")
    document["scenarios"].append(document["scenarios"][0].copy())
    _write_yaml(tmp_path / "suites" / "duplicate.yaml", document)

    with pytest.raises(LabCatalogConfigurationError, match="duplicate scenario_id 'repeated'"):
        LabCatalog.from_directory(tmp_path / "suites", _log_profiles(tmp_path))


def test_rejects_duplicate_suite_ids_across_files(tmp_path: Path) -> None:
    suites = tmp_path / "suites"
    _write_yaml(suites / "one.yaml", _suite("same", "scenario-a"))
    _write_yaml(suites / "two.yaml", _suite("same", "scenario-b"))

    with pytest.raises(LabCatalogConfigurationError, match="duplicate suite_id 'same'"):
        LabCatalog.from_directory(suites, _log_profiles(tmp_path))


@pytest.mark.parametrize("fixture_observations", [None, {}, {"metrics": [], "logs": []}])
def test_fixture_mode_requires_observations(
    tmp_path: Path, fixture_observations: object
) -> None:
    document = _suite("suite", "missing-observations")
    if fixture_observations is None:
        del document["scenarios"][0]["fixture_observations"]
    else:
        document["scenarios"][0]["fixture_observations"] = fixture_observations
    _write_yaml(tmp_path / "suites" / "suite.yaml", document)

    with pytest.raises(LabCatalogConfigurationError, match="fixture_observations"):
        LabCatalog.from_directory(tmp_path / "suites", _log_profiles(tmp_path))


def test_rejects_scenario_with_unknown_log_profile(tmp_path: Path) -> None:
    _write_yaml(
        tmp_path / "suites" / "suite.yaml",
        _suite("suite", "unknown-log", log_type="not_registered"),
    )

    with pytest.raises(LabCatalogConfigurationError, match="unknown log_type 'not_registered'"):
        LabCatalog.from_directory(tmp_path / "suites", _log_profiles(tmp_path))


def test_unknown_scenario_raises_lookup_error(tmp_path: Path) -> None:
    _write_yaml(tmp_path / "suites" / "suite.yaml", _suite("suite", "known"))
    catalog = LabCatalog.from_directory(tmp_path / "suites", _log_profiles(tmp_path))

    with pytest.raises(LabScenarioNotFoundError, match="unknown"):
        catalog.get_scenario("suite", "unknown")


def test_public_serialization_excludes_private_ground_truth(tmp_path: Path) -> None:
    _write_yaml(tmp_path / "suites" / "suite.yaml", _suite("suite", "scenario"))
    scenario = LabCatalog.from_directory(
        tmp_path / "suites", _log_profiles(tmp_path)
    ).get_scenario("suite", "scenario")

    public = scenario.to_public_dict()

    assert scenario.expected_root_cause == "database endpoint is incorrect"
    assert "expected_root_cause" not in public
    assert "database endpoint is incorrect" not in str(public)
    assert public == {
        "suite_id": "suite",
        "scenario_id": "scenario",
        "public_metadata": {
            "name": "scenario scenario",
            "application": "Shop",
            "problem_id": "scenario-detection-1",
            "service": "checkout",
            "environment": "production",
            "severity": "critical",
            "description": "Checkout requests return errors.",
            "fault_type": "request_failure",
            "phase": "Detection / RCA",
        },
        "execution_mode": "fixture",
        "signal_family": "metrics_and_logs",
        "log_type": "application_json",
        "application_id": None,
        "baseline_timeout_seconds": 300,
        "alert_timeout_seconds": 300,
        "recovery_timeout_seconds": 300,
        "domain": "cloud",
        "runtime_kind": "aiopslab",
        "target_ref": None,
        "explanation": None,
        "expected_alert_names": [],
        "simulator_scenario": None,
        "prediction_ref": None,
    }
    assert jsonable_encoder(scenario) == public
    public["public_metadata"]["service"] = "detached"
    assert scenario.public_metadata.service == "checkout"


def test_loaded_scenario_is_recursively_immutable(tmp_path: Path) -> None:
    _write_yaml(tmp_path / "suites" / "suite.yaml", _suite("suite", "scenario"))
    scenario = LabCatalog.from_directory(
        tmp_path / "suites", _log_profiles(tmp_path)
    ).get_scenario("suite", "scenario")

    with pytest.raises(ValidationError):
        scenario.public_metadata.service = "changed"
    with pytest.raises(ValidationError):
        scenario.fixture_observations.metrics[0].value = 0


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("execution_mode", "simulation"),
        ("signal_family", "metrics and logs"),
    ],
)
def test_rejects_unknown_mode_and_non_identifier_signal_family(
    tmp_path: Path, field: str, value: str
) -> None:
    document = _suite("suite", "scenario")
    document["scenarios"][0][field] = value
    _write_yaml(tmp_path / "suites" / "suite.yaml", document)

    with pytest.raises(LabCatalogConfigurationError, match=field):
        LabCatalog.from_directory(tmp_path / "suites", _log_profiles(tmp_path))


@pytest.mark.parametrize("missing", ["application", "problem_id", "environment"])
def test_rejects_missing_required_public_metadata(tmp_path: Path, missing: str) -> None:
    document = _suite("suite", "scenario")
    del document["scenarios"][0]["public_metadata"][missing]
    _write_yaml(tmp_path / "suites" / "suite.yaml", document)

    with pytest.raises(LabCatalogConfigurationError, match=missing):
        LabCatalog.from_directory(tmp_path / "suites", _log_profiles(tmp_path))


@pytest.mark.parametrize(
    "observations",
    [
        {"metrics": "not-a-list", "logs": []},
        {"metrics": [{"value": 1.0}], "logs": []},
        {"metrics": [], "logs": [{"level": "ERROR"}]},
        {"metrics": [{"name": "cpu", "value": 1.0, "extra": True}], "logs": []},
    ],
)
def test_rejects_malformed_fixture_observations(
    tmp_path: Path, observations: object
) -> None:
    document = _suite("suite", "scenario")
    document["scenarios"][0]["fixture_observations"] = observations
    _write_yaml(tmp_path / "suites" / "suite.yaml", document)

    with pytest.raises(LabCatalogConfigurationError, match="fixture_observations"):
        LabCatalog.from_directory(tmp_path / "suites", _log_profiles(tmp_path))


def test_rejects_duplicate_yaml_keys(tmp_path: Path) -> None:
    suites = tmp_path / "suites"
    suites.mkdir(parents=True)
    (suites / "duplicate.yaml").write_text(
        "suite_id: first\nsuite_id: second\nname: Suite\ndescription: Test\nscenarios: []\n",
        encoding="utf-8",
    )

    with pytest.raises(LabCatalogConfigurationError, match="duplicate YAML key 'suite_id'"):
        LabCatalog.from_directory(suites, _log_profiles(tmp_path))


@pytest.mark.parametrize("alias", ["expected_root_cause", "expectedRootCause", "rootCause", "groundTruth"])
def test_rejects_nested_ground_truth_aliases(tmp_path: Path, alias: str) -> None:
    document = _suite("suite", "scenario")
    document["scenarios"][0]["fixture_observations"]["logs"][0][alias] = "hidden"
    _write_yaml(tmp_path / "suites" / "suite.yaml", document)

    with pytest.raises(LabCatalogConfigurationError, match="private ground truth"):
        LabCatalog.from_directory(tmp_path / "suites", _log_profiles(tmp_path))


def test_rejects_normalized_ground_truth_value_leaking_into_public_data(tmp_path: Path) -> None:
    document = _suite("suite", "scenario")
    document["scenarios"][0]["public_metadata"]["description"] = (
        "  DATABASE   ENDPOINT IS INCORRECT  "
    )
    _write_yaml(tmp_path / "suites" / "suite.yaml", document)

    with pytest.raises(LabCatalogConfigurationError, match="private ground truth"):
        LabCatalog.from_directory(tmp_path / "suites", _log_profiles(tmp_path))

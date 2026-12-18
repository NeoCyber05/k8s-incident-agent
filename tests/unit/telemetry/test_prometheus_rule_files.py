from __future__ import annotations

from pathlib import Path

import yaml

from k8s_incident_agent.lab.application_catalog import ApplicationCatalog


REPO_ROOT = Path(__file__).resolve().parents[3]
APPLICATIONS = REPO_ROOT / "config" / "lab" / "applications"
SOURCES = REPO_ROOT / "config" / "lab" / "telemetry_sources.yaml"
RECORDING_RULES = REPO_ROOT / "config" / "prometheus" / "recording_rules" / "aiopslab.yaml"
ALERT_RULES = REPO_ROOT / "config" / "prometheus" / "alert_rules" / "aiopslab.yaml"


def _rules(path: Path) -> list[dict]:
    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    return [rule for group in document["groups"] for rule in group["rules"]]


def test_recording_rules_implement_every_catalogued_canonical_signal() -> None:
    catalog = ApplicationCatalog.from_directory(APPLICATIONS, SOURCES)
    expected = {
        signal
        for application in catalog.list_applications()
        for signal in application.signals.model_dump().values()
    }

    actual = {rule["record"] for rule in _rules(RECORDING_RULES)}

    assert expected <= actual


def test_http_recording_rules_select_destination_proxy_metrics_by_service_namespace() -> None:
    rules = _rules(RECORDING_RULES)
    http_rules = [rule for rule in rules if "istio_requests_total" in rule["expr"] or "istio_request_duration_milliseconds_bucket" in rule["expr"]]

    assert http_rules
    for rule in http_rules:
        assert "destination_service_namespace=" in rule["expr"]
        assert 'reporter="destination"' in rule["expr"]
        assert 'job="istio-mesh"' in rule["expr"]
        assert "destination_canonical_service" in rule["expr"]


def test_error_ratio_retains_a_zero_series_for_services_without_5xx() -> None:
    error_rules = [rule for rule in _rules(RECORDING_RULES) if rule["record"] == "app:http_errors:ratio1m"]

    assert len(error_rules) == 2
    for rule in error_rules:
        assert "or on (destination_canonical_service)" in rule["expr"]


def test_alert_rules_emit_vietops_identity_without_ground_truth_or_run_id() -> None:
    rules = _rules(ALERT_RULES)
    required_labels = {
        "application",
        "service",
        "namespace",
        "environment",
        "severity",
        "log_type",
        "telemetry_source",
    }

    assert rules
    for rule in rules:
        assert required_labels <= set(rule["labels"])
        serialized = yaml.safe_dump(rule).casefold()
        assert "expected_root_cause" not in serialized
        assert "ground_truth" not in serialized
        assert "benchmark_run_id" not in serialized


def test_live_scenario_environment_matches_recording_rules() -> None:
    suites = yaml.safe_load((REPO_ROOT / "config" / "lab" / "suites" / "aiopslab.yaml").read_text(encoding="utf-8"))
    recording = yaml.safe_load(RECORDING_RULES.read_text(encoding="utf-8"))
    environments = {
        (rule["labels"]["application"], rule["labels"]["environment"])
        for group in recording["groups"] for rule in group["rules"]
        if "application" in rule.get("labels", {})
    }

    for scenario in suites["scenarios"]:
        if scenario["execution_mode"] == "telemetry":
            assert (scenario["application_id"], scenario["public_metadata"]["environment"]) in environments

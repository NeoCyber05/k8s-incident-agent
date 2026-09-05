from __future__ import annotations

from pathlib import Path

import yaml

from aiops_its.lab.application_catalog import ApplicationCatalog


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

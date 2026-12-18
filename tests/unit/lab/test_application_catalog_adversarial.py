from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import pytest
import yaml

from k8s_incident_agent.lab.application_catalog import (
    ApplicationCatalog,
    ApplicationCatalogConfigurationError,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
APPLICATIONS_PATH = REPO_ROOT / "config" / "lab" / "applications"
TELEMETRY_SOURCES_PATH = REPO_ROOT / "config" / "lab" / "telemetry_sources.yaml"


@pytest.fixture
def valid_app_doc() -> dict[str, Any]:
    raw = (APPLICATIONS_PATH / "hotel-reservation.yaml").read_text(encoding="utf-8")
    return yaml.safe_load(raw)


def write_single_app(directory: Path, filename: str, doc: dict[str, Any]) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / filename
    target.write_text(yaml.safe_dump(doc), encoding="utf-8")
    return target


# ==============================================================================
# 1. DUPLICATE ANOMALIES (NAMESPACE & GATEWAY PORT)
# ==============================================================================


def test_adversarial_duplicate_namespace(tmp_path: Path, valid_app_doc: dict[str, Any]) -> None:
    app_dir = tmp_path / "apps"
    doc1 = copy.deepcopy(valid_app_doc)
    doc1["application_id"] = "app-alpha"
    doc1["namespace"] = "collision-namespace"
    doc1["frontend"]["gateway_port"] = 32010

    doc2 = copy.deepcopy(valid_app_doc)
    doc2["application_id"] = "app-beta"
    doc2["namespace"] = "collision-namespace"  # EXACT DUPLICATE
    doc2["frontend"]["gateway_port"] = 32011

    write_single_app(app_dir, "alpha.yaml", doc1)
    write_single_app(app_dir, "beta.yaml", doc2)

    with pytest.raises(
        ApplicationCatalogConfigurationError,
        match="duplicate namespace 'collision-namespace'",
    ):
        ApplicationCatalog.from_directory(app_dir, TELEMETRY_SOURCES_PATH)


def test_adversarial_duplicate_gateway_port(tmp_path: Path, valid_app_doc: dict[str, Any]) -> None:
    app_dir = tmp_path / "apps"
    doc1 = copy.deepcopy(valid_app_doc)
    doc1["application_id"] = "app-alpha"
    doc1["namespace"] = "ns-alpha"
    doc1["frontend"]["gateway_port"] = 32050

    doc2 = copy.deepcopy(valid_app_doc)
    doc2["application_id"] = "app-beta"
    doc2["namespace"] = "ns-beta"
    doc2["frontend"]["gateway_port"] = 32050  # EXACT DUPLICATE GATEWAY PORT

    write_single_app(app_dir, "alpha.yaml", doc1)
    write_single_app(app_dir, "beta.yaml", doc2)

    with pytest.raises(
        ApplicationCatalogConfigurationError,
        match="duplicate gateway_port 32050",
    ):
        ApplicationCatalog.from_directory(app_dir, TELEMETRY_SOURCES_PATH)


# ==============================================================================
# 2. PORT BOUNDARY AND OUT-OF-RANGE ANOMALIES
# ==============================================================================


@pytest.mark.parametrize(
    "bad_gateway_port, reason",
    [
        (29999, "below Kubernetes NodePort range (30000)"),
        (0, "zero port"),
        (-1, "negative port"),
        (80, "standard HTTP port instead of NodePort"),
        (8080, "standard service port instead of NodePort"),
        (32768, "above Kubernetes NodePort range (32767)"),
        (65535, "maximum TCP port outside NodePort range"),
        (70000, "out-of-range port"),
    ],
)
def test_adversarial_gateway_port_out_of_range(
    tmp_path: Path,
    valid_app_doc: dict[str, Any],
    bad_gateway_port: int,
    reason: str,
) -> None:
    app_dir = tmp_path / "apps"
    doc = copy.deepcopy(valid_app_doc)
    doc["frontend"]["gateway_port"] = bad_gateway_port
    write_single_app(app_dir, "bad_port.yaml", doc)

    with pytest.raises(
        ApplicationCatalogConfigurationError,
        match="invalid application",
    ):
        ApplicationCatalog.from_directory(app_dir, TELEMETRY_SOURCES_PATH)


@pytest.mark.parametrize(
    "bad_frontend_port",
    [
        0,
        -1,
        -80,
        65536,
        100000,
    ],
)
def test_adversarial_frontend_port_out_of_range(
    tmp_path: Path,
    valid_app_doc: dict[str, Any],
    bad_frontend_port: int,
) -> None:
    app_dir = tmp_path / "apps"
    doc = copy.deepcopy(valid_app_doc)
    doc["frontend"]["port"] = bad_frontend_port
    write_single_app(app_dir, "bad_frontend_port.yaml", doc)

    with pytest.raises(
        ApplicationCatalogConfigurationError,
        match="invalid application",
    ):
        ApplicationCatalog.from_directory(app_dir, TELEMETRY_SOURCES_PATH)


# ==============================================================================
# 3. MISSING REQUIRED FIELDS ANOMALIES
# ==============================================================================


@pytest.mark.parametrize(
    "field_to_remove",
    [
        "application_id",
        "display_name",
        "runtime",
        "namespace",
        "telemetry_source",
        "frontend",
        "baseline_traffic",
        "health",
        "services",
        "signals",
        "log_type",
    ],
)
def test_adversarial_missing_top_level_required_fields(
    tmp_path: Path,
    valid_app_doc: dict[str, Any],
    field_to_remove: str,
) -> None:
    app_dir = tmp_path / "apps"
    doc = copy.deepcopy(valid_app_doc)
    del doc[field_to_remove]
    write_single_app(app_dir, f"missing_{field_to_remove}.yaml", doc)

    with pytest.raises(
        ApplicationCatalogConfigurationError,
        match="invalid application",
    ):
        ApplicationCatalog.from_directory(app_dir, TELEMETRY_SOURCES_PATH)


@pytest.mark.parametrize(
    "nested_parent, nested_field",
    [
        ("frontend", "service"),
        ("frontend", "port"),
        ("frontend", "gateway_port"),
        ("baseline_traffic", "requests_per_second"),
        ("baseline_traffic", "readiness_success_ratio"),
        ("health", "telemetry_freshness_seconds"),
        ("health", "required_workloads"),
        ("health", "required_services"),
        ("signals", "traffic"),
        ("signals", "errors"),
        ("signals", "latency_p95"),
        ("signals", "saturation"),
    ],
)
def test_adversarial_missing_nested_required_fields(
    tmp_path: Path,
    valid_app_doc: dict[str, Any],
    nested_parent: str,
    nested_field: str,
) -> None:
    app_dir = tmp_path / "apps"
    doc = copy.deepcopy(valid_app_doc)
    del doc[nested_parent][nested_field]
    write_single_app(app_dir, f"missing_{nested_parent}_{nested_field}.yaml", doc)

    with pytest.raises(
        ApplicationCatalogConfigurationError,
        match="invalid application",
    ):
        ApplicationCatalog.from_directory(app_dir, TELEMETRY_SOURCES_PATH)


# ==============================================================================
# 4. EXTRA FIELDS FORBIDDEN ANOMALIES (STRICT FROZEN MODEL)
# ==============================================================================


def test_adversarial_extra_top_level_field_forbidden(
    tmp_path: Path, valid_app_doc: dict[str, Any]
) -> None:
    app_dir = tmp_path / "apps"
    doc = copy.deepcopy(valid_app_doc)
    doc["malicious_extra_field"] = "exploit"
    write_single_app(app_dir, "extra_field.yaml", doc)

    with pytest.raises(
        ApplicationCatalogConfigurationError,
        match="Extra inputs are not permitted",
    ):
        ApplicationCatalog.from_directory(app_dir, TELEMETRY_SOURCES_PATH)


@pytest.mark.parametrize("parent", ["frontend", "baseline_traffic", "health", "signals"])
def test_adversarial_extra_nested_field_forbidden(
    tmp_path: Path, valid_app_doc: dict[str, Any], parent: str
) -> None:
    app_dir = tmp_path / "apps"
    doc = copy.deepcopy(valid_app_doc)
    doc[parent]["unexpected_key"] = 12345
    write_single_app(app_dir, f"extra_{parent}.yaml", doc)

    with pytest.raises(
        ApplicationCatalogConfigurationError,
        match="Extra inputs are not permitted",
    ):
        ApplicationCatalog.from_directory(app_dir, TELEMETRY_SOURCES_PATH)


# ==============================================================================
# 5. SYNTACTIC AND SEMANTIC MALFORMED DATA
# ==============================================================================


@pytest.mark.parametrize(
    "invalid_namespace",
    [
        "UPPERCASE_NS",
        "has_underscores",
        "-leading-dash",
        "trailing-dash-",
        "has.dots",
        "a" * 64,  # > 63 characters
        "",
        "   ",
    ],
)
def test_adversarial_invalid_namespace_format(
    tmp_path: Path, valid_app_doc: dict[str, Any], invalid_namespace: str
) -> None:
    app_dir = tmp_path / "apps"
    doc = copy.deepcopy(valid_app_doc)
    doc["namespace"] = invalid_namespace
    write_single_app(app_dir, "bad_ns.yaml", doc)

    with pytest.raises(
        ApplicationCatalogConfigurationError,
        match="invalid application",
    ):
        ApplicationCatalog.from_directory(app_dir, TELEMETRY_SOURCES_PATH)


@pytest.mark.parametrize(
    "invalid_ratio",
    [
        0.0,    # gt=0 required
        -0.5,
        1.01,   # le=1 required
        2.0,
    ],
)
def test_adversarial_readiness_success_ratio_bounds(
    tmp_path: Path, valid_app_doc: dict[str, Any], invalid_ratio: float
) -> None:
    app_dir = tmp_path / "apps"
    doc = copy.deepcopy(valid_app_doc)
    doc["baseline_traffic"]["readiness_success_ratio"] = invalid_ratio
    write_single_app(app_dir, "bad_ratio.yaml", doc)

    with pytest.raises(
        ApplicationCatalogConfigurationError,
        match="invalid application",
    ):
        ApplicationCatalog.from_directory(app_dir, TELEMETRY_SOURCES_PATH)


@pytest.mark.parametrize(
    "invalid_rps",
    [
        0,      # ge=1 required
        -5,
        101,    # le=100 required
        999,
    ],
)
def test_adversarial_requests_per_second_bounds(
    tmp_path: Path, valid_app_doc: dict[str, Any], invalid_rps: int
) -> None:
    app_dir = tmp_path / "apps"
    doc = copy.deepcopy(valid_app_doc)
    doc["baseline_traffic"]["requests_per_second"] = invalid_rps
    write_single_app(app_dir, "bad_rps.yaml", doc)

    with pytest.raises(
        ApplicationCatalogConfigurationError,
        match="invalid application",
    ):
        ApplicationCatalog.from_directory(app_dir, TELEMETRY_SOURCES_PATH)


def test_adversarial_duplicate_service_ids(
    tmp_path: Path, valid_app_doc: dict[str, Any]
) -> None:
    app_dir = tmp_path / "apps"
    doc = copy.deepcopy(valid_app_doc)
    doc["services"] = [
        {"service_id": "service-alpha"},
        {"service_id": "service-alpha"},  # DUPLICATE
    ]
    write_single_app(app_dir, "dup_services.yaml", doc)

    with pytest.raises(
        ApplicationCatalogConfigurationError,
        match="service_id values must be unique within an application",
    ):
        ApplicationCatalog.from_directory(app_dir, TELEMETRY_SOURCES_PATH)


def test_adversarial_non_mapping_yaml_document(tmp_path: Path) -> None:
    app_dir = tmp_path / "apps"
    app_dir.mkdir()
    (app_dir / "list_doc.yaml").write_text("- item1\n- item2\n", encoding="utf-8")

    with pytest.raises(
        ApplicationCatalogConfigurationError,
        match="application document must be a mapping",
    ):
        ApplicationCatalog.from_directory(app_dir, TELEMETRY_SOURCES_PATH)


def test_adversarial_nonexistent_directory(tmp_path: Path) -> None:
    nonexistent = tmp_path / "does_not_exist"
    with pytest.raises(
        ApplicationCatalogConfigurationError,
        match="application directory does not exist",
    ):
        ApplicationCatalog.from_directory(nonexistent, TELEMETRY_SOURCES_PATH)

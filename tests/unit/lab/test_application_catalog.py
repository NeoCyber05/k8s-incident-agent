from __future__ import annotations

import json
from pathlib import Path

import pytest

from aiops_its.lab.application_catalog import (
    ApplicationCatalog,
    ApplicationCatalogConfigurationError,
)


REPO_ROOT = Path(__file__).resolve().parents[3]
APPLICATIONS_PATH = REPO_ROOT / "config" / "lab" / "applications"
TELEMETRY_SOURCES_PATH = REPO_ROOT / "config" / "lab" / "telemetry_sources.yaml"


def test_loads_aiopslab_application_packs_in_stable_order() -> None:
    catalog = ApplicationCatalog.from_directory(
        APPLICATIONS_PATH,
        TELEMETRY_SOURCES_PATH,
    )

    assert [item.application_id for item in catalog.list_applications()] == [
        "hotel-reservation",
        "social-network",
    ]
    hotel = catalog.get("hotel-reservation")
    assert hotel.namespace == "test-hotel-reservation"
    assert hotel.frontend.service == "frontend"
    assert hotel.frontend.port == 5000
    assert hotel.telemetry_source == "aiopslab-cluster"
    assert hotel.signals.model_dump() == {
        "traffic": "app:http_requests:rate1m",
        "errors": "app:http_errors:ratio1m",
        "latency_p95": "app:http_request_duration:p95",
        "saturation": "app:container_cpu:ratio",
    }

    social = catalog.get("social-network")
    assert social.namespace == "test-social-network"
    assert social.frontend.service == "nginx-thrift"
    assert social.frontend.port == 8080
    assert {service.service_id for service in social.services} >= {"user-service"}


def test_rejects_application_with_unknown_telemetry_source(tmp_path: Path) -> None:
    applications = tmp_path / "applications"
    applications.mkdir()
    (applications / "broken.yaml").write_text(
        """
application_id: broken-app
display_name: Broken App
runtime: aiopslab_kubernetes
namespace: broken-app
telemetry_source: missing-source
frontend: {service: frontend, port: 8080}
services: [{service_id: frontend}]
signals:
  traffic: app_http_requests_rate1m
  errors: app_http_errors_ratio1m
  latency_p95: app_http_request_duration_p95
  saturation: app_container_cpu_ratio
log_type: application_json
""".strip(),
        encoding="utf-8",
    )

    with pytest.raises(
        ApplicationCatalogConfigurationError,
        match="unknown telemetry source 'missing-source'",
    ):
        ApplicationCatalog.from_directory(applications, TELEMETRY_SOURCES_PATH)


def test_rejects_duplicate_application_ids(tmp_path: Path) -> None:
    applications = tmp_path / "applications"
    applications.mkdir()
    document = """
application_id: duplicate-app
display_name: Duplicate App
runtime: aiopslab_kubernetes
namespace: duplicate-app
telemetry_source: aiopslab-cluster
frontend: {service: frontend, port: 8080}
services: [{service_id: frontend}]
signals:
  traffic: app_http_requests_rate1m
  errors: app_http_errors_ratio1m
  latency_p95: app_http_request_duration_p95
  saturation: app_container_cpu_ratio
log_type: application_json
""".strip()
    (applications / "one.yaml").write_text(document, encoding="utf-8")
    (applications / "two.yaml").write_text(document, encoding="utf-8")

    with pytest.raises(
        ApplicationCatalogConfigurationError,
        match="duplicate application_id 'duplicate-app'",
    ):
        ApplicationCatalog.from_directory(applications, TELEMETRY_SOURCES_PATH)


def test_public_application_data_contains_no_evaluation_ground_truth() -> None:
    catalog = ApplicationCatalog.from_directory(
        APPLICATIONS_PATH,
        TELEMETRY_SOURCES_PATH,
    )

    public_json = json.dumps(
        [item.to_public_dict() for item in catalog.list_applications()],
        sort_keys=True,
    ).casefold()
    assert "expected_root_cause" not in public_json
    assert "ground_truth" not in public_json


def test_rejects_duplicate_yaml_keys(tmp_path: Path) -> None:
    sources = tmp_path / "sources.yaml"
    sources.write_text(
        """
sources:
  - source_id: one
    type: prometheus
    url: http://prometheus:9090
    url: http://other-prometheus:9090
""".strip(),
        encoding="utf-8",
    )

    with pytest.raises(ApplicationCatalogConfigurationError, match="duplicate YAML key"):
        ApplicationCatalog.from_directory(APPLICATIONS_PATH, sources)

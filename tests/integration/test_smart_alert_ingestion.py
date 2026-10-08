"""Ingestion-path regression tests for Task 9's smart-alerting evidence bridge.

Exercises the real webhook -> AlertService.ingest_alertmanager_payload ->
AlertRecordModel path (same shape as test_alertmanager_webhook.py) with a
smart-alerting payload, proving:

  - a valid evidence annotation pair survives the existing allowlist/
    normalization path unmolested;
  - a malformed/future/unknown-schema-version annotation pair is dropped
    (never silently accepted as-is), while the alert itself still ingests
    normally -- an invalid evidence annotation must never block ingestion
    of the underlying alert;
  - a non-smart (base) alert's ingestion is completely unaffected by any of
    this.
"""

from __future__ import annotations

import time

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from aiops_its.alerts.persistence import AlertRecordModel
from aiops_its.alerts.service import normalize_alertmanager_item
from aiops_its.apps.api import create_app
from aiops_its.platform_kernel.config import settings
from aiops_its.platform_kernel.database import Base


@pytest.fixture
async def app_and_client():
    from fastapi.testclient import TestClient

    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    app = create_app(session_factory=session_factory)

    with TestClient(app) as client:
        yield client, session_factory

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await engine.dispose()


@pytest.fixture
def valid_headers():
    return {
        "Authorization": f"Bearer {settings.WEBHOOK_SECRET}",
        "Content-Type": "application/json",
    }


def _smart_payload(*, evaluated_at: str, schema_version: str, fingerprint: str) -> dict:
    return {
        "status": "firing",
        "labels": {
            "alertname": "ITSCameraBitrateAnomaly",
            "detector": "smart",
            "domain": "its",
            "severity": "warning",
            "service": "CAM-01",
            "environment": "pilot",
            "source_id": "vietops-local",
            "segment": "simulator",
            "application_id": "its-traffic-network",
            "monitor_id": "camera-bitrate-seasonal-anomaly",
            "entity_id": "CAM-01",
            "scope_type": "camera",
            "signal_family": "its_video_quality",
            "log_type": "its_device_json",
        },
        "annotations": {
            "summary": "Camera CAM-01 lệch baseline theo chu kỳ",
            "detection_evaluated_at": evaluated_at,
            "detection_schema_version": schema_version,
        },
        "startsAt": "2026-10-07T12:00:00Z",
        "fingerprint": fingerprint,
    }


def test_evidence_annotation_survives_normalization():
    """Design doc's scenario, with a "now"-relative timestamp.

    (The design doc's illustrative literal ``"1760000000"`` is a fixed
    epoch second that is already more than ``MAX_EVIDENCE_AGE_SECONDS`` in
    the past by the time this suite runs against a real clock -- using a
    relative timestamp here keeps the test meaningful indefinitely instead
    of silently bit-rotting into a false failure.)
    """

    recent = str(int(time.time()) - 5)
    raw = {
        "labels": {"alertname": "ITSCameraBitrateAnomaly", "service": "CAM-01"},
        "annotations": {"detection_evaluated_at": recent, "detection_schema_version": "1"},
    }
    normalized = normalize_alertmanager_item(raw)
    assert normalized.annotations["detection_evaluated_at"] == recent
    assert normalized.annotations["detection_schema_version"] == "1"


@pytest.mark.asyncio
async def test_valid_evidence_annotation_survives_the_full_ingestion_path(app_and_client, valid_headers):
    client, session_factory = app_and_client
    now = str(int(time.time()) - 5)
    payload = {"alerts": [_smart_payload(evaluated_at=now, schema_version="1", fingerprint="smart-valid-1")]}

    response = client.post("/api/v1/webhooks/alertmanager", headers=valid_headers, json=payload)
    assert response.status_code == 202
    assert response.json()["accepted"] == 1

    async with session_factory() as session:
        row = (
            await session.execute(select(AlertRecordModel).where(AlertRecordModel.fingerprint == "smart-valid-1"))
        ).scalar_one()
        assert row.annotations["detection_evaluated_at"] == now
        assert row.annotations["detection_schema_version"] == "1"
        assert row.annotations["summary"] == "Camera CAM-01 lệch baseline theo chu kỳ"


@pytest.mark.parametrize(
    "evaluated_at,schema_version",
    [
        ("not-a-number", "1"),
        (str(int(time.time()) + 999999), "1"),  # far-future
        (str(int(time.time()) - 5), "99"),  # unknown schema version
        (str(int(time.time()) - 5), ""),  # missing schema version
    ],
)
@pytest.mark.asyncio
async def test_malformed_evidence_annotations_are_dropped_but_the_alert_still_ingests(
    app_and_client, valid_headers, evaluated_at, schema_version
):
    client, session_factory = app_and_client
    fingerprint = f"smart-invalid-{hash((evaluated_at, schema_version)) & 0xffff}"
    payload = {"alerts": [_smart_payload(evaluated_at=evaluated_at, schema_version=schema_version, fingerprint=fingerprint)]}

    response = client.post("/api/v1/webhooks/alertmanager", headers=valid_headers, json=payload)
    assert response.status_code == 202
    # The alert itself is accepted even though its evidence annotations are invalid.
    assert response.json()["accepted"] == 1

    async with session_factory() as session:
        row = (
            await session.execute(select(AlertRecordModel).where(AlertRecordModel.fingerprint == fingerprint))
        ).scalar_one()
        assert "detection_evaluated_at" not in row.annotations
        assert "detection_schema_version" not in row.annotations
        assert row.annotations["summary"] == "Camera CAM-01 lệch baseline theo chu kỳ"


@pytest.mark.asyncio
async def test_a_base_non_smart_alert_ingests_exactly_as_before(app_and_client, valid_headers):
    """Regression: ingestion of a plain (non-smart) alert is unaffected by the new allowlist code."""

    client, session_factory = app_and_client
    payload = {
        "alerts": [
            {
                "status": "firing",
                "labels": {
                    "alertname": "ITSCabinetPowerFailure",
                    "cabinet_id": "CB-01",
                    "service": "CB-01",
                    "environment": "development",
                    "severity": "critical",
                },
                "annotations": {
                    "summary": "Tủ kỹ thuật CB-01 mất nguồn lưới",
                    "runbook_hint": "check_cabinet_circuit_breaker",
                },
                "startsAt": "2026-10-07T12:00:00Z",
                "fingerprint": "base-alert-1",
            }
        ]
    }

    response = client.post("/api/v1/webhooks/alertmanager", headers=valid_headers, json=payload)
    assert response.status_code == 202
    assert response.json()["accepted"] == 1

    async with session_factory() as session:
        row = (
            await session.execute(select(AlertRecordModel).where(AlertRecordModel.fingerprint == "base-alert-1"))
        ).scalar_one()
        assert row.annotations == {
            "summary": "Tủ kỹ thuật CB-01 mất nguồn lưới",
            "runbook_hint": "check_cabinet_circuit_breaker",
        }
        assert "detection_evaluated_at" not in row.annotations

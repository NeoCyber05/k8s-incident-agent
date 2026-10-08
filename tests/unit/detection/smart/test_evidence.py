"""Unit tests for Task 9's smart-alerting -> RCA evidence bridge.

Covers both halves of ``aiops_its.detection.smart.evidence``:
``EvidenceRef.from_alert`` (built strictly from an alert's own labels/
annotations -- never a channel for arbitrary PromQL or a fetch target) and
``SmartEvidenceAdapter.collect`` (resolves the latest retained snapshot via
``SmartMonitorRepository``, and reports "missing"/"mismatch" explicitly
rather than fabricating plausible-looking evidence).
"""

from __future__ import annotations

import time
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import aiops_its.detection.smart.persistence  # noqa: F401  — register tables on Base.metadata
from aiops_its.detection.smart.evidence import (
    SUPPORTED_SCHEMA_VERSION,
    EvidenceRef,
    SmartEvidenceAdapter,
    parse_bounded_evidence_epoch,
)
from aiops_its.detection.smart.lifecycle import new_alarm
from aiops_its.detection.smart.models import DataStatus, EvaluationResult, SeriesKey
from aiops_its.detection.smart.repository import MonitorIdentity, SmartMonitorRepository
from aiops_its.platform_kernel.database import Base

NOW = datetime(2026, 10, 7, 12, 0, tzinfo=timezone.utc)
NOW_EPOCH = NOW.timestamp()

_IDENTITY = dict(
    source_id="vietops-local",
    segment="simulator",
    environment="pilot",
    application_id="its-traffic-network",
    monitor_id="camera-bitrate-seasonal-anomaly",
    entity_id="CAM-01",
)


def _alert(*, labels=None, annotations=None):
    return SimpleNamespace(
        labels={"detector": "smart", **_IDENTITY, **(labels or {})},
        annotations={
            "detection_evaluated_at": str(NOW_EPOCH),
            "detection_schema_version": SUPPORTED_SCHEMA_VERSION,
            **(annotations or {}),
        },
    )


# --- parse_bounded_evidence_epoch ---------------------------------------


def test_parse_bounded_evidence_epoch_accepts_recent_past():
    assert parse_bounded_evidence_epoch(str(NOW_EPOCH - 60), now=NOW_EPOCH) == NOW_EPOCH - 60


def test_parse_bounded_evidence_epoch_rejects_non_numeric():
    assert parse_bounded_evidence_epoch("not-a-number", now=NOW_EPOCH) is None


def test_parse_bounded_evidence_epoch_rejects_nan_and_inf():
    assert parse_bounded_evidence_epoch("nan", now=NOW_EPOCH) is None
    assert parse_bounded_evidence_epoch("inf", now=NOW_EPOCH) is None


def test_parse_bounded_evidence_epoch_rejects_future_beyond_skew():
    assert parse_bounded_evidence_epoch(str(NOW_EPOCH + 3600), now=NOW_EPOCH) is None


def test_parse_bounded_evidence_epoch_tolerates_small_clock_skew():
    assert parse_bounded_evidence_epoch(str(NOW_EPOCH + 10), now=NOW_EPOCH) == NOW_EPOCH + 10


def test_parse_bounded_evidence_epoch_rejects_too_far_in_the_past():
    assert parse_bounded_evidence_epoch(str(NOW_EPOCH - 30 * 24 * 3600), now=NOW_EPOCH) is None


def test_parse_bounded_evidence_epoch_rejects_none():
    assert parse_bounded_evidence_epoch(None, now=NOW_EPOCH) is None


# --- EvidenceRef.from_alert ----------------------------------------------


def test_from_alert_builds_ref_for_a_valid_smart_alert():
    alert = _alert()
    ref = EvidenceRef.from_alert(alert)
    assert ref is not None
    assert ref.monitor_id == "camera-bitrate-seasonal-anomaly"
    assert ref.entity_id == "CAM-01"
    assert ref.schema_version == SUPPORTED_SCHEMA_VERSION


def test_from_alert_rejects_non_smart_detector_label():
    alert = _alert(labels={"detector": "legacy_promql"})
    assert EvidenceRef.from_alert(alert) is None


def test_from_alert_rejects_missing_detector_label():
    labels = {"detector": "smart", **_IDENTITY}
    del labels["detector"]
    alert = SimpleNamespace(labels=labels, annotations={
        "detection_evaluated_at": str(NOW_EPOCH),
        "detection_schema_version": SUPPORTED_SCHEMA_VERSION,
    })
    assert EvidenceRef.from_alert(alert) is None


@pytest.mark.parametrize("missing", list(_IDENTITY))
def test_from_alert_rejects_any_missing_identity_label(missing):
    labels = {"detector": "smart", **_IDENTITY}
    del labels[missing]
    alert = SimpleNamespace(
        labels=labels,
        annotations={
            "detection_evaluated_at": str(NOW_EPOCH),
            "detection_schema_version": SUPPORTED_SCHEMA_VERSION,
        },
    )
    assert EvidenceRef.from_alert(alert) is None


def test_from_alert_rejects_malformed_evaluated_at():
    alert = _alert(annotations={"detection_evaluated_at": "<script>alert(1)</script>"})
    assert EvidenceRef.from_alert(alert) is None


def test_from_alert_rejects_future_evaluated_at():
    alert = _alert(annotations={"detection_evaluated_at": str(NOW_EPOCH + 999999)})
    assert EvidenceRef.from_alert(alert) is None


def test_from_alert_rejects_unknown_schema_version():
    alert = _alert(annotations={"detection_schema_version": "99"})
    assert EvidenceRef.from_alert(alert) is None


def test_from_alert_rejects_missing_schema_version():
    alert = _alert(annotations={"detection_schema_version": ""})
    assert EvidenceRef.from_alert(alert) is None


def test_from_alert_never_treats_annotation_as_a_query_or_url():
    """An annotation value shaped like PromQL/a URL is just a string here.

    ``from_alert`` only ever interprets ``detection_evaluated_at`` as a
    bounded float and ``detection_schema_version`` as an exact-match
    string -- there is no code path that executes or fetches either one.
    """

    alert = _alert(
        annotations={"detection_evaluated_at": "http://evil.example/?q=up%20or%20on()%20vector(1)"}
    )
    assert EvidenceRef.from_alert(alert) is None


# --- SmartEvidenceAdapter.collect ----------------------------------------


@pytest.fixture
async def session():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        yield session
    await engine.dispose()


def _monitor_identity() -> MonitorIdentity:
    return MonitorIdentity(**_IDENTITY)


def _result(*, entity_id: str = "CAM-01", anomalous: bool | None = True) -> EvaluationResult:
    key = SeriesKey(
        source_id=_IDENTITY["source_id"],
        segment=_IDENTITY["segment"],
        environment=_IDENTITY["environment"],
        application_id=_IDENTITY["application_id"],
        metric="camera_bitrate",
        entity_id=entity_id,
    )
    return EvaluationResult(
        key=key,
        monitor_id=_IDENTITY["monitor_id"],
        config_version="1",
        model_version="test-v1",
        evaluated_at=NOW_EPOCH,
        data_status=DataStatus.READY,
        anomalous=anomalous,
        reason="fixture",
        details={},
    )


@pytest.mark.asyncio
async def test_collect_reports_missing_evidence_explicitly_when_no_row_exists(session):
    adapter = SmartEvidenceAdapter(session)
    alert = _alert()
    payload = await adapter.collect(alert, {})
    assert payload == {
        "available": False,
        "reason": "missing_evidence_snapshot",
        "monitor_id": "camera-bitrate-seasonal-anomaly",
        "entity_id": "CAM-01",
    }


@pytest.mark.asyncio
async def test_collect_returns_not_a_smart_alert_for_a_non_smart_alert(session):
    adapter = SmartEvidenceAdapter(session)
    alert = _alert(labels={"detector": "legacy_promql"})
    payload = await adapter.collect(alert, {})
    assert payload["available"] is False
    assert payload["reason"] == "not_a_smart_alert_or_invalid_detection_annotations"


@pytest.mark.asyncio
async def test_collect_resolves_the_latest_retained_snapshot(session):
    repo = SmartMonitorRepository(session)
    identity = _monitor_identity()
    claim = await repo.claim(identity, "worker-a", NOW)
    result = _result()
    state = new_alarm(result, "alert")
    committed = await repo.commit_evaluation(claim, state, result, NOW, periodic_snapshot=True)
    assert committed is not None

    adapter = SmartEvidenceAdapter(session)
    alert = _alert()
    payload = await adapter.collect(alert, {})
    assert payload["available"] is True
    assert payload["monitor_id"] == "camera-bitrate-seasonal-anomaly"
    assert payload["entity_id"] == "CAM-01"
    assert payload["data_status"] == DataStatus.READY.value
    assert payload["anomalous"] is True


@pytest.mark.asyncio
async def test_collect_never_resolves_a_ref_whose_entity_does_not_match_the_alert(session, monkeypatch):
    """A resolved snapshot embedding a different entity than the alert's own labels must never be surfaced."""

    repo = SmartMonitorRepository(session)
    identity = _monitor_identity()
    claim = await repo.claim(identity, "worker-a", NOW)
    # Commit a result whose series key's entity_id ("CAM-99") does NOT match
    # the alert's own entity_id label ("CAM-01") -- simulating a corrupted/
    # stale repository row, independent of how it got that way.
    mismatched_result = _result(entity_id="CAM-99")
    state = new_alarm(mismatched_result, "alert")
    committed = await repo.commit_evaluation(claim, state, mismatched_result, NOW, periodic_snapshot=True)
    assert committed is not None

    adapter = SmartEvidenceAdapter(session)
    alert = _alert()  # asserts entity_id == CAM-01
    payload = await adapter.collect(alert, {})
    assert payload["available"] is False
    assert payload["reason"] == "entity_mismatch"


@pytest.mark.asyncio
async def test_collect_does_not_fabricate_a_plausible_summary_when_unavailable(session):
    adapter = SmartEvidenceAdapter(session)
    alert = _alert()
    payload = await adapter.collect(alert, {})
    assert payload["available"] is False
    # No band/ETA/peer-shaped keys leak into an "unavailable" payload.
    for forbidden_key in ("details", "anomalous", "data_status", "evaluated_at"):
        assert forbidden_key not in payload

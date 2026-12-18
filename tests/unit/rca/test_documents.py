"""Unit tests for RCA documents mapping."""

from __future__ import annotations

from datetime import datetime, timezone
import pytest

from k8s_incident_agent.rca.documents import (
    document_to_evidence,
    document_to_rca_run,
    document_to_report,
    evidence_to_document,
    rca_run_to_document,
    report_to_document,
)
from k8s_incident_agent.rca.domain import EvidenceReference, RcaReport, RcaRun, RcaState


def test_rca_run_document_roundtrip():
    now = datetime(2026, 10, 12, 1, 0, tzinfo=timezone.utc)
    run = RcaRun(
        id="run-1",
        alert_id="alert-1",
        analysis_version=2,
        state=RcaState.COMPLETED,
        provider="ollama",
        model="qwen",
        started_at=now,
        completed_at=now,
        attempt=1,
    )
    doc = rca_run_to_document(run)
    assert doc["_id"] == "run-1"
    assert doc["alert_id"] == "alert-1"
    assert doc["state"] == "COMPLETED"

    reconstructed = document_to_rca_run(doc)
    assert reconstructed.id == run.id
    assert reconstructed.alert_id == run.alert_id
    assert reconstructed.state == RcaState.COMPLETED
    assert reconstructed.analysis_version == 2


def test_evidence_document_roundtrip():
    now = datetime(2026, 10, 12, 1, 0, tzinfo=timezone.utc)
    ev = EvidenceReference(
        id="ev-1",
        run_id="run-1",
        type="METRIC",
        query_template_id="tpl-1",
        parameters={"service": "api"},
        time_range={"start": 0, "end": 10},
        checksum="chk1",
        redacted_excerpt="excerpt",
        freshness=now,
    )
    doc = evidence_to_document(ev)
    assert doc["_id"] == "ev-1"
    assert doc["type"] == "METRIC"

    reconstructed = document_to_evidence(doc)
    assert reconstructed.id == ev.id
    assert reconstructed.query_template_id == "tpl-1"
    assert reconstructed.parameters == {"service": "api"}


def test_report_document_roundtrip():
    now = datetime(2026, 10, 12, 1, 0, tzinfo=timezone.utc)
    rep = RcaReport(
        id="rep-1",
        run_id="run-1",
        summary="Service overloaded",
        root_causes=[{"title": "High CPU", "confidence": 0.9}],
        suggested_actions=[{"type": "restart"}],
        missing_data=[],
        overall_confidence=0.9,
        created_at=now,
    )
    doc = report_to_document(rep)
    assert doc["_id"] == "rep-1"
    assert doc["summary"] == "Service overloaded"

    reconstructed = document_to_report(doc)
    assert reconstructed.id == rep.id
    assert reconstructed.summary == rep.summary
    assert reconstructed.overall_confidence == 0.9

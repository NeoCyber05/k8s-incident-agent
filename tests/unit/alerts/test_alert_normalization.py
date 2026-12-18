import json
from pathlib import Path
from k8s_incident_agent.alerts.service import normalize_alertmanager_item


def test_normalize_valid_alertmanager_item():
    item = {
        "status": "firing",
        "labels": {
            "alertname": "HighErrorRate",
            "service": "sample-service",
            "environment": "development",
            "severity": "critical",
            "extra_unwanted_label": "ignore_me",
        },
        "annotations": {
            "summary": "Sample service error rate is high",
            "runbook_hint": "inspect_error_logs",
            "description": "More than 10% errors",
        },
        "startsAt": "2026-08-26T10:00:00.000Z",
        "endsAt": "0001-01-01T00:00:00Z",
        "fingerprint": "a1b2c3d4e5f60718",
    }

    norm = normalize_alertmanager_item(item)
    assert norm.fingerprint == "a1b2c3d4e5f60718"
    assert norm.alert_name == "HighErrorRate"
    assert norm.service == "sample-service"
    assert norm.environment == "development"
    assert norm.severity == "critical"
    assert norm.status == "firing"
    assert "summary" in norm.annotations
    assert norm.starts_at is not None


def test_fingerprint_deterministic_fallback():
    item_without_fp = {
        "status": "firing",
        "labels": {
            "alertname": "HighRequestLatency",
            "service": "sample-service",
            "environment": "development",
            "severity": "warning",
        },
        "annotations": {"summary": "p95 latency high"},
        "startsAt": "2026-08-26T10:00:00.000Z",
    }
    norm1 = normalize_alertmanager_item(item_without_fp)
    norm2 = normalize_alertmanager_item(item_without_fp)

    assert norm1.fingerprint is not None
    assert len(norm1.fingerprint) == 64  # SHA-256
    assert norm1.fingerprint == norm2.fingerprint

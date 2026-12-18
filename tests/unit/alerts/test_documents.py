"""Unit tests for MongoDB document mapping for AlertRecord."""

from datetime import datetime, timezone
from k8s_incident_agent.alerts.domain import AlertRecord, AlertStatus
from k8s_incident_agent.alerts.documents import alert_to_document, alert_from_document


def test_alert_document_roundtrip():
    now = datetime(2026, 10, 12, 10, 0, 0, tzinfo=timezone.utc)
    ends = datetime(2026, 10, 12, 11, 0, 0, tzinfo=timezone.utc)
    alert = AlertRecord(
        id="alert-123",
        fingerprint="fp-abc",
        alert_name="HighCpuLoad",
        service="order-service",
        environment="production",
        severity="critical",
        status=AlertStatus.FIRING,
        starts_at=now,
        ends_at=ends,
        labels={"node": "node-1", "team": "sre"},
        annotations={"summary": "High CPU usage"},
        received_at=now,
        version=2,
        last_seen_at=now,
        content_hash="hash-1234",
    )

    doc = alert_to_document(alert)
    assert doc["_id"] == "alert-123"
    assert doc["fingerprint"] == "fp-abc"
    assert doc["alert_name"] == "HighCpuLoad"
    assert doc["service"] == "order-service"
    assert doc["environment"] == "production"
    assert doc["severity"] == "critical"
    assert doc["status"] == "FIRING"
    assert doc["starts_at"] == now
    assert doc["ends_at"] == ends
    assert doc["version"] == 2
    assert doc["labels"] == {"node": "node-1", "team": "sre"}
    assert doc["annotations"] == {"summary": "High CPU usage"}

    restored = alert_from_document(doc)
    assert restored.id == alert.id
    assert restored.fingerprint == alert.fingerprint
    assert restored.alert_name == alert.alert_name
    assert restored.service == alert.service
    assert restored.environment == alert.environment
    assert restored.severity == alert.severity
    assert restored.status == alert.status
    assert restored.starts_at == alert.starts_at
    assert restored.ends_at == alert.ends_at
    assert restored.labels == alert.labels
    assert restored.annotations == alert.annotations
    assert restored.received_at == alert.received_at
    assert restored.version == alert.version
    assert restored.last_seen_at == alert.last_seen_at
    assert restored.content_hash == alert.content_hash

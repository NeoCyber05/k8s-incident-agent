from datetime import datetime, timezone

from k8s_incident_agent.alerts.domain import (
    AlertRecord,
    AlertStatus,
    compute_alert_content_hash,
)


def _raise(
    *,
    severity: str = "critical",
    labels: dict | None = None,
    annotations: dict | None = None,
) -> AlertRecord:
    return AlertRecord.raise_alert(
        fingerprint="fp-1",
        alert_name="HighErrorRate",
        service="sample-service",
        environment="development",
        severity=severity,
        starts_at=datetime(2026, 8, 26, 10, 0, 0, tzinfo=timezone.utc),
        labels=labels
        or {
            "alertname": "HighErrorRate",
            "service": "sample-service",
            "environment": "development",
            "severity": severity,
        },
        annotations=annotations
        or {"summary": "Sample service error rate is high"},
    )


def test_compute_alert_content_hash_is_stable_and_ignores_key_order():
    left = compute_alert_content_hash(
        severity="critical",
        service="sample-service",
        environment="development",
        labels={"b": "2", "a": "1"},
        annotations={"summary": "x", "description": "y"},
    )
    right = compute_alert_content_hash(
        severity="critical",
        service="sample-service",
        environment="development",
        labels={"a": "1", "b": "2"},
        annotations={"description": "y", "summary": "x"},
    )
    assert left == right
    assert len(left) == 64


def test_compute_alert_content_hash_changes_with_mutable_fields():
    base = compute_alert_content_hash(
        severity="critical",
        service="sample-service",
        environment="development",
        labels={"service": "sample-service"},
        annotations={"summary": "a"},
    )
    changed = compute_alert_content_hash(
        severity="warning",
        service="sample-service",
        environment="development",
        labels={"service": "sample-service"},
        annotations={"summary": "a"},
    )
    assert base != changed


def test_firing_alert_starts_once():
    starts_at = datetime(2026, 8, 26, 10, 0, 0, tzinfo=timezone.utc)
    alert = _raise()

    assert alert.status == AlertStatus.FIRING
    assert alert.fingerprint == "fp-1"
    assert alert.starts_at == starts_at
    assert alert.ends_at is None
    assert alert.content_hash
    assert alert.last_seen_at is not None

    # Duplicate firing with same content: heartbeat only
    before_hash = alert.content_hash
    before_version = alert.version
    seen_at = datetime(2026, 8, 26, 10, 1, 0, tzinfo=timezone.utc)
    duplicate_result = alert.apply_firing(
        starts_at=starts_at,
        severity=alert.severity,
        service=alert.service,
        environment=alert.environment,
        labels=alert.labels,
        annotations=alert.annotations,
        seen_at=seen_at,
    )
    assert duplicate_result.changed is False
    assert duplicate_result.should_start_rca is False
    assert duplicate_result.content_changed is False
    assert duplicate_result.should_enqueue_initial is False
    assert duplicate_result.should_enqueue_resolved is False
    assert alert.last_seen_at == seen_at
    assert alert.content_hash == before_hash
    assert alert.version == before_version

    # Same firing with changed content: snapshot + hash, no new RCA
    content_seen = datetime(2026, 8, 26, 10, 2, 0, tzinfo=timezone.utc)
    new_labels = {**alert.labels, "severity": "warning"}
    content_result = alert.apply_firing(
        starts_at=starts_at,
        severity="warning",
        service=alert.service,
        environment=alert.environment,
        labels=new_labels,
        annotations=alert.annotations,
        seen_at=content_seen,
    )
    assert content_result.changed is True
    assert content_result.content_changed is True
    assert content_result.should_start_rca is False
    assert content_result.should_enqueue_initial is False
    assert alert.severity == "warning"
    assert alert.labels == new_labels
    assert alert.content_hash != before_hash
    assert alert.last_seen_at == content_seen
    assert alert.version == before_version

    # Resolution transition
    resolved_at = datetime(2026, 8, 26, 10, 5, 0, tzinfo=timezone.utc)
    resolve_result = alert.apply_resolved(ends_at=resolved_at)
    assert resolve_result.changed is True
    assert resolve_result.should_enqueue_resolved is True
    assert resolve_result.should_start_rca is False
    assert alert.status == AlertStatus.RESOLVED
    assert alert.ends_at == resolved_at

    # Second resolve should be idempotent
    resolve_again = alert.apply_resolved(ends_at=resolved_at)
    assert resolve_again.changed is False
    assert resolve_again.should_enqueue_resolved is False

    # Reopen: RESOLVED -> FIRING starts next RCA + INITIAL
    reopen_at = datetime(2026, 8, 26, 10, 10, 0, tzinfo=timezone.utc)
    reopen = alert.apply_firing(
        starts_at=reopen_at,
        severity="critical",
        service=alert.service,
        environment=alert.environment,
        labels={**alert.labels, "severity": "critical"},
        annotations=alert.annotations,
        seen_at=reopen_at,
    )
    assert reopen.changed is True
    assert reopen.should_start_rca is True
    assert reopen.should_enqueue_initial is True
    assert reopen.should_enqueue_resolved is False
    assert alert.status == AlertStatus.FIRING
    assert alert.ends_at is None
    assert alert.version == before_version + 2

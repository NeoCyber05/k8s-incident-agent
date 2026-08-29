from datetime import datetime, timezone
from aiops_its.alerts.domain import AlertRecord, AlertStatus


def test_firing_alert_starts_once():
    starts_at = datetime(2026, 8, 26, 10, 0, 0, tzinfo=timezone.utc)
    alert = AlertRecord.raise_alert(
        fingerprint="fp-1",
        alert_name="HighErrorRate",
        service="sample-service",
        environment="development",
        severity="critical",
        starts_at=starts_at,
        labels={"service": "sample-service", "severity": "critical"},
        annotations={"summary": "Sample service error rate is high"},
    )

    assert alert.status == AlertStatus.FIRING
    assert alert.fingerprint == "fp-1"
    assert alert.starts_at == starts_at
    assert alert.ends_at is None

    # Duplicate firing should not trigger new RCA
    duplicate_result = alert.apply_firing(starts_at=starts_at)
    assert duplicate_result.changed is False
    assert duplicate_result.should_start_rca is False

    # Resolution transition
    resolved_at = datetime(2026, 8, 26, 10, 5, 0, tzinfo=timezone.utc)
    resolve_result = alert.apply_resolved(ends_at=resolved_at)
    assert resolve_result.changed is True
    assert alert.status == AlertStatus.RESOLVED
    assert alert.ends_at == resolved_at

    # Second resolve should be idempotent
    resolve_again = alert.apply_resolved(ends_at=resolved_at)
    assert resolve_again.changed is False

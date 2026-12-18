import json
import logging
import pytest
from pydantic import ValidationError
from prometheus_client import generate_latest

from k8s_incident_agent.platform_kernel.config import Settings
from k8s_incident_agent.platform_kernel.metrics import (
    AIOPS_REGISTRY,
    ALLOWED_WORK_QUEUE_LABEL_NAMES,
    FORBIDDEN_WORK_QUEUE_LABEL_NAMES,
    aiops_notification_delivery_seconds,
    aiops_work_claim_total,
    aiops_work_complete_total,
    aiops_work_duration_seconds,
    aiops_work_queue_age_seconds,
    aiops_work_recovered_total,
    aiops_work_wake_total,
)
from k8s_incident_agent.platform_kernel.observability import JSONLogFormatter, redact_diagnostics


WORK_QUEUE_METRICS = [
    aiops_work_claim_total,
    aiops_work_complete_total,
    aiops_work_recovered_total,
    aiops_work_wake_total,
    aiops_work_queue_age_seconds,
    aiops_work_duration_seconds,
    aiops_notification_delivery_seconds,
]


def test_work_queue_metrics_registered_with_exact_labels():
    """Verify all work queue metrics are registered with the expected label names."""
    assert aiops_work_claim_total._labelnames == ("kind", "result")
    assert aiops_work_complete_total._labelnames == ("kind", "result")
    assert aiops_work_recovered_total._labelnames == ("kind",)
    assert aiops_work_wake_total._labelnames == ("result",)
    assert aiops_work_queue_age_seconds._labelnames == ("kind",)
    assert aiops_work_duration_seconds._labelnames == ("kind", "result")
    assert aiops_notification_delivery_seconds._labelnames == ("channel", "phase", "result")

    for metric in WORK_QUEUE_METRICS:
        for label in metric._labelnames:
            assert label in ALLOWED_WORK_QUEUE_LABEL_NAMES, (
                f"Metric {metric._name} has unexpected label: {label}"
            )


def test_work_queue_metrics_strictly_exclude_forbidden_labels():
    """Ensure no queue metric allows high-cardinality or diagnostic leak labels."""
    for metric in WORK_QUEUE_METRICS:
        for forbidden in FORBIDDEN_WORK_QUEUE_LABEL_NAMES:
            assert forbidden not in metric._labelnames, (
                f"Metric {metric._name} illegally includes forbidden label '{forbidden}'"
            )

    # Attempting to query or increment with invalid labels must raise ValueError
    with pytest.raises(ValueError):
        aiops_work_claim_total.labels(alert_id="123", kind="rca", result="success")

    with pytest.raises(ValueError):
        aiops_work_duration_seconds.labels(service="sample-service", kind="rca", result="completed")

    with pytest.raises(ValueError):
        aiops_notification_delivery_seconds.labels(
            channel="telegram", phase="initial", result="sent", error="Internal Server Error"
        )


def test_record_metrics_and_verify_prometheus_exposition():
    """Record metrics across queue lifecycle events and verify Prometheus output format."""
    aiops_work_claim_total.labels(kind="rca", result="success").inc()
    aiops_work_claim_total.labels(kind="notification", result="empty").inc()

    aiops_work_complete_total.labels(kind="rca", result="completed").inc()
    aiops_work_complete_total.labels(kind="notification", result="sent").inc()

    aiops_work_recovered_total.labels(kind="rca").inc(3)
    aiops_work_recovered_total.labels(kind="notification").inc(1)

    aiops_work_wake_total.labels(result="woken").inc()
    aiops_work_wake_total.labels(result="timeout").inc()
    aiops_work_wake_total.labels(result="reconnect").inc()

    aiops_work_queue_age_seconds.labels(kind="rca").observe(0.35)
    aiops_work_queue_age_seconds.labels(kind="notification").observe(0.08)

    aiops_work_duration_seconds.labels(kind="rca", result="completed").observe(2.5)
    aiops_notification_delivery_seconds.labels(
        channel="telegram", phase="initial", result="sent"
    ).observe(0.15)

    exposition = generate_latest(AIOPS_REGISTRY).decode("utf-8")

    assert 'aiops_work_claim_total{kind="rca",result="success"}' in exposition
    assert 'aiops_work_claim_total{kind="notification",result="empty"}' in exposition
    assert 'aiops_work_complete_total{kind="rca",result="completed"}' in exposition
    assert 'aiops_work_recovered_total{kind="rca"}' in exposition
    assert 'aiops_work_wake_total{result="woken"}' in exposition
    assert 'aiops_work_wake_total{result="reconnect"}' in exposition
    assert 'aiops_work_queue_age_seconds_count{kind="rca"}' in exposition
    assert 'aiops_work_duration_seconds_count{kind="rca",result="completed"}' in exposition
    assert (
        'aiops_notification_delivery_seconds_count{channel="telegram",phase="initial",result="sent"}'
        in exposition
    )


def test_redact_diagnostics_sanitizes_credentials_and_tokens():
    """Verify diagnostic string redactor removes sensitive credentials."""
    raw_dsn = "postgresql+asyncpg://k8s_incident_agent:super_secret_pw@db.prod.internal:5432/k8s_incident_agent"
    redacted_dsn = redact_diagnostics(raw_dsn)
    assert "super_secret_pw" not in redacted_dsn
    assert "://k8s_incident_agent:[REDACTED]@db.prod.internal:5432/k8s_incident_agent" in redacted_dsn

    raw_telegram = "https://api.telegram.org/bot123456789:ABCdefGHIjklMNOpqrsTUVwxyz/sendMessage"
    redacted_telegram = redact_diagnostics(raw_telegram)
    assert "123456789:ABCdefGHIjklMNOpqrsTUVwxyz" not in redacted_telegram
    assert "[REDACTED_TELEGRAM_TOKEN]" in redacted_telegram

    raw_bearer = "Authorization: Bearer token_secret_12345_value"
    redacted_bearer = redact_diagnostics(raw_bearer)
    assert "token_secret_12345_value" not in redacted_bearer
    assert "Bearer [REDACTED]" in redacted_bearer


def test_json_log_formatter_structured_fields_and_redaction():
    """Verify JSONLogFormatter serializes queue metadata attributes and redacts exceptions."""
    formatter = JSONLogFormatter(service_name="test-worker")
    record = logging.LogRecord(
        name="k8s_incident_agent.test",
        level=logging.INFO,
        pathname=__file__,
        lineno=10,
        msg="Work processed successfully",
        args=(),
        exc_info=None,
    )
    record.work_id = "work-123"
    record.run_id = "run-456"
    record.attempt = 2
    record.claimed_by = "rca-worker-abc"
    record.phase = "initial"
    record.kind = "rca"
    record.result = "completed"

    formatted = formatter.format(record)
    parsed = json.loads(formatted)

    assert parsed["service"] == "test-worker"
    assert parsed["work_id"] == "work-123"
    assert parsed["run_id"] == "run-456"
    assert parsed["attempt"] == 2
    assert parsed["claimed_by"] == "rca-worker-abc"
    assert parsed["phase"] == "initial"
    assert parsed["kind"] == "rca"
    assert parsed["result"] == "completed"

    # Test exception redaction
    try:
        raise ValueError("Failed connecting to postgresql://admin:secret123@postgres:5432/db")
    except Exception:
        import sys
        record_with_exc = logging.LogRecord(
            name="k8s_incident_agent.test",
            level=logging.ERROR,
            pathname=__file__,
            lineno=20,
            msg="Database connection failure",
            args=(),
            exc_info=sys.exc_info(),
        )
        exc_formatted = formatter.format(record_with_exc)
        exc_parsed = json.loads(exc_formatted)
        assert "secret123" not in exc_parsed["exception"]
        assert "[REDACTED]" in exc_parsed["exception"]


def test_config_metrics_ports_validation():
    """Verify worker metrics port settings exist and validate port bounds."""
    config = Settings()
    assert config.RCA_METRICS_PORT == 9101
    assert config.NOTIFICATION_METRICS_PORT == 9102

    # Port below 1024 should fail validation
    with pytest.raises(ValidationError):
        Settings(RCA_METRICS_PORT=80)

    with pytest.raises(ValidationError):
        Settings(NOTIFICATION_METRICS_PORT=70000)


@pytest.mark.asyncio
async def test_worker_wake_metrics_recording():
    """Verify that _wait_for_wake records woken, timeout, and reconnect metrics."""
    from k8s_incident_agent.apps.rca_worker import RcaWorker, start_metrics_server as rca_start_metrics
    from k8s_incident_agent.apps.notification_worker import NotificationWorker, start_metrics_server as notif_start_metrics
    from k8s_incident_agent.platform_kernel.work_wake import WorkKind

    class MockListener:
        def __init__(self, return_values):
            self._return_values = list(return_values)

        async def wait(self, timeout_seconds: float):
            if self._return_values:
                return self._return_values.pop(0)
            return set()

    # Test RCA worker wake scenarios
    # 1. Normal wake
    rca_worker = RcaWorker(wake_listener=MockListener([{WorkKind.RCA}]))
    initial_woken = aiops_work_wake_total.labels(result="woken")._value.get()
    woken = await rca_worker._wait_for_wake(timeout=1.0)
    assert WorkKind.RCA in woken
    assert aiops_work_wake_total.labels(result="woken")._value.get() == initial_woken + 1

    # 2. Reconnect (both kinds returned)
    rca_worker_rec = RcaWorker(wake_listener=MockListener([{WorkKind.RCA, WorkKind.NOTIFICATION}]))
    initial_rec = aiops_work_wake_total.labels(result="reconnect")._value.get()
    woken_rec = await rca_worker_rec._wait_for_wake(timeout=1.0)
    assert len(woken_rec) > 1
    assert aiops_work_wake_total.labels(result="reconnect")._value.get() == initial_rec + 1

    # 3. Timeout (empty returned)
    rca_worker_timeout = RcaWorker(wake_listener=MockListener([set()]))
    initial_timeout = aiops_work_wake_total.labels(result="timeout")._value.get()
    woken_timeout = await rca_worker_timeout._wait_for_wake(timeout=0.01)
    assert woken_timeout == set()
    assert aiops_work_wake_total.labels(result="timeout")._value.get() == initial_timeout + 1

    # Test start_metrics_server doesn't crash on invalid/bound port
    rca_start_metrics(-1)
    notif_start_metrics(-1)


from datetime import datetime, timezone
import pytest

from aiops_its.alerts.domain import AlertRecord, is_predictive
from aiops_its.notifications.telegram import (
    format_enrichment_message,
    format_initial_message,
    format_resolved_message,
    format_telegram_message,
)
from aiops_its.rca.domain import RcaReport


@pytest.fixture
def sample_alert():
    return AlertRecord.raise_alert(
        fingerprint="fp-test-tmpl",
        alert_name="HighCpuUsage",
        service="payment-service",
        environment="production",
        severity="critical",
        starts_at=datetime(2026, 9, 12, 10, 0, 0, tzinfo=timezone.utc),
    )


def _predictive_alert():
    return AlertRecord.raise_alert(
        fingerprint="fp-pred",
        alert_name="ITSCabinetOverheatPredicted",
        service="CB-01",
        environment="development",
        severity="warning",
        starts_at=datetime(2026, 10, 4, 10, 0, tzinfo=timezone.utc),
        labels={"domain": "its", "predictive": "true", "cabinet_id": "CB-01"},
        annotations={"summary": "Tủ CB-01 dự báo quá nhiệt: đạt 66°C sau 10 phút nếu giữ xu hướng"},
    )


def test_is_predictive_reads_label(sample_alert):
    assert is_predictive(_predictive_alert())
    assert not is_predictive(sample_alert)


def test_initial_message_marks_early_warning():
    msg = format_initial_message(_predictive_alert(), ui_base_url="https://aiops.internal")
    assert msg.startswith("🟠 CẢNH BÁO SỚM")
    assert "Chưa có sự cố" in msg
    assert "dự báo quá nhiệt" in msg


def test_initial_message_for_outage_unchanged(sample_alert):
    assert format_initial_message(sample_alert).startswith("🔴 FIRING")


@pytest.fixture
def sample_report():
    return RcaReport(
        id="rep-test-tmpl",
        run_id="run-test-tmpl",
        summary="Deadlock in payment worker pool caused CPU spike",
        root_causes=[
            {
                "rank": 1,
                "title": "Thread pool deadlock",
                "explanation": "Lock inversion in transaction manager",
                "confidence": 0.95,
                "evidence_ids": ["ev-1"],
            }
        ],
        suggested_actions=[
            {
                "priority": 1,
                "action": "Restart payment worker pool",
                "reason": "Clear thread deadlock",
                "risk": "LOW",
            }
        ],
        missing_data=[],
        overall_confidence=0.95,
    )


def test_format_initial_message(sample_alert):
    msg = format_initial_message(sample_alert, ui_base_url="https://aiops.internal")

    assert "🔴 FIRING — HighCpuUsage" in msg
    assert "Service: payment-service / production" in msg
    assert "Severity: critical" in msg
    assert "Status: RCA in progress..." in msg
    assert f"Details: https://aiops.internal/alerts/{sample_alert.id}" in msg
    # Phải không chứa thông tin RCA giả định
    assert "Deadlock" not in msg


def test_format_enrichment_message(sample_alert, sample_report):
    msg = format_enrichment_message(sample_alert, sample_report, ui_base_url="https://aiops.internal")

    assert "🔴 FIRING — HighCpuUsage" in msg
    assert "Service: payment-service / production" in msg
    assert "Severity: critical" in msg
    assert "RCA: Thread pool deadlock (95%)" in msg
    assert "Summary: Deadlock in payment worker pool caused CPU spike" in msg
    assert "1. Restart payment worker pool" in msg
    assert f"Details: https://aiops.internal/alerts/{sample_alert.id}" in msg


def test_format_resolved_message_with_report(sample_alert, sample_report):
    sample_alert.apply_resolved(datetime.now(timezone.utc))
    msg = format_resolved_message(sample_alert, sample_report, ui_base_url="https://aiops.internal")

    assert "🟢 RESOLVED — HighCpuUsage" in msg
    assert "Service: payment-service / production" in msg
    assert "Status: Incident resolved" in msg
    assert "RCA: Thread pool deadlock (95%)" in msg
    assert "Summary: Deadlock in payment worker pool caused CPU spike" in msg
    assert f"Details: https://aiops.internal/alerts/{sample_alert.id}" in msg


def test_format_resolved_message_without_report(sample_alert):
    sample_alert.apply_resolved(datetime.now(timezone.utc))
    msg = format_resolved_message(sample_alert, report=None, ui_base_url="https://aiops.internal")

    assert "🟢 RESOLVED — HighCpuUsage" in msg
    assert "Service: payment-service / production" in msg
    assert "Status: Incident resolved" in msg
    assert f"Details: https://aiops.internal/alerts/{sample_alert.id}" in msg
    assert "RCA:" not in msg


def test_format_telegram_message_backward_compatibility(sample_alert, sample_report):
    msg_legacy = format_telegram_message(sample_alert, sample_report, ui_base_url="https://aiops.internal")
    msg_enrich = format_enrichment_message(sample_alert, sample_report, ui_base_url="https://aiops.internal")
    assert msg_legacy == msg_enrich


def test_templates_do_not_contain_secrets_or_raw_reasoning(sample_alert, sample_report):
    # Đưa raw thoughts vào report
    sample_report.agent_thoughts = ["Internal private scratchpad thought: secret_token_12345"]
    msg_initial = format_initial_message(sample_alert)
    msg_enrich = format_enrichment_message(sample_alert, sample_report)
    msg_resolved = format_resolved_message(sample_alert, sample_report)

    for msg in (msg_initial, msg_enrich, msg_resolved):
        assert "secret_token_12345" not in msg
        assert "scratchpad" not in msg
        # Action Control Plane boundary: suggested action chỉ hiển thị dạng text
        # Không được có callback button tự ý execute mutation
        assert "callback_data" not in msg

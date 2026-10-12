from datetime import datetime, timezone
import pytest

from aiops_its.alerts.domain import AlertRecord, is_predictive
from aiops_its.notifications.telegram import (
    build_alert_keyboard,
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
    assert msg.startswith("🟠 <b>CẢNH BÁO SỚM")
    assert "Chưa có sự cố" in msg
    assert "dự báo quá nhiệt" in msg


def test_initial_message_for_outage_unchanged(sample_alert):
    assert format_initial_message(sample_alert).startswith("🔴 <b>FIRING")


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

    assert "🔴 <b>FIRING · HighCpuUsage</b>" in msg
    assert "<b>Service:</b> <code>payment-service</code> · production" in msg
    assert "<b>Severity:</b> CRITICAL" in msg
    assert "AI đang phân tích nguyên nhân gốc" in msg
    assert f"Chi tiết: https://aiops.internal/alerts/{sample_alert.id}" in msg
    # Phải không chứa thông tin RCA giả định
    assert "Deadlock" not in msg


def test_format_enrichment_message(sample_alert, sample_report):
    msg = format_enrichment_message(sample_alert, sample_report, ui_base_url="https://aiops.internal")

    assert "🔴 <b>FIRING · HighCpuUsage</b>" in msg
    assert "Cloud / Kubernetes" in msg
    assert "<blockquote>Thread pool deadlock <b>(95%)</b></blockquote>" in msg
    assert "<blockquote expandable>Deadlock in payment worker pool caused CPU spike</blockquote>" in msg
    assert "🛠 <b>Đề xuất xử lý</b>" in msg
    assert "1. Restart payment worker pool <i>(rủi ro thấp)</i>" in msg
    assert f"Chi tiết: https://aiops.internal/alerts/{sample_alert.id}" in msg


def test_format_resolved_message_with_report(sample_alert, sample_report):
    sample_alert.apply_resolved(datetime.now(timezone.utc))
    msg = format_resolved_message(sample_alert, sample_report, ui_base_url="https://aiops.internal")

    assert "🟢 <b>RESOLVED · HighCpuUsage</b>" in msg
    assert "<code>payment-service</code> · production" in msg
    assert "Sự cố đã được khắc phục" in msg
    assert "RCA: Thread pool deadlock <b>(95%)</b>" in msg
    assert "Deadlock in payment worker pool caused CPU spike" in msg
    assert f"Chi tiết: https://aiops.internal/alerts/{sample_alert.id}" in msg


def test_format_resolved_message_without_report(sample_alert):
    sample_alert.apply_resolved(datetime.now(timezone.utc))
    msg = format_resolved_message(sample_alert, report=None, ui_base_url="https://aiops.internal")

    assert "🟢 <b>RESOLVED · HighCpuUsage</b>" in msg
    assert "Sự cố đã được khắc phục" in msg
    assert f"Chi tiết: https://aiops.internal/alerts/{sample_alert.id}" in msg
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


def test_enrichment_escapes_html_from_llm_text(sample_alert, sample_report):
    sample_report.summary = "pool <size> & timeout"
    msg = format_enrichment_message(sample_alert, sample_report)
    assert "pool &lt;size&gt; &amp; timeout" in msg
    assert "<size>" not in msg


def test_its_enrichment_is_advisory(sample_report):
    msg = format_enrichment_message(_predictive_alert(), sample_report)
    assert "Khuyến nghị cho đội hiện trường" in msg
    assert "ITS hiện trường" in msg
    assert "cần phê duyệt" not in msg


SESSION_ID = "12345678-1234-5678-1234-567812345678"


def _callbacks(markup):
    return [button["callback_data"] for row in markup["inline_keyboard"] for button in row]


def test_cloud_alert_keyboard_offers_remediation(sample_alert):
    data = _callbacks(build_alert_keyboard(sample_alert, SESSION_ID))
    assert f"inc:fix:{SESSION_ID}" in data
    assert f"inc:rca:{SESSION_ID}" in data
    assert f"discuss:{SESSION_ID}" in data
    assert all(len(item.encode()) <= 64 for item in data)


def test_its_alert_keyboard_is_advice_only():
    data = _callbacks(build_alert_keyboard(_predictive_alert(), SESSION_ID))
    assert f"inc:advise:{SESSION_ID}" in data
    assert not any(item.startswith("inc:fix:") for item in data)


def test_keyboard_requires_session_and_shrinks_when_resolved(sample_alert):
    assert build_alert_keyboard(sample_alert, None) is None
    assert _callbacks(build_alert_keyboard(sample_alert, SESSION_ID, resolved=True)) == [f"discuss:{SESSION_ID}"]

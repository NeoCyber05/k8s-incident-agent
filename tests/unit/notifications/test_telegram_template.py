from datetime import datetime, timezone
from k8s_incident_agent.alerts.domain import AlertRecord
from k8s_incident_agent.notifications.telegram import format_telegram_message
from k8s_incident_agent.rca.domain import RcaReport


def test_telegram_message_formatting():
    alert = AlertRecord.raise_alert(
        fingerprint="fp-tg-1",
        alert_name="HighErrorRate",
        service="sample-service",
        environment="development",
        severity="critical",
        starts_at=datetime(2026, 8, 26, 10, 0, 0, tzinfo=timezone.utc),
    )
    alert.id = "alert-tg-1"

    report = RcaReport(
        id="rep-tg-1",
        run_id="run-tg-1",
        summary="Service sample-service has elevated 5xx error rate",
        root_causes=[
            {
                "rank": 1,
                "title": "Database connection pool exhaustion",
                "explanation": "High error rate correlated with connection timeout logs",
                "confidence": 0.92,
                "evidence_ids": ["ev-1"],
            }
        ],
        suggested_actions=[
            {
                "priority": 1,
                "action": "Inspect active and waiting database connections",
                "reason": "Verify pool exhaustion",
                "risk": "LOW",
            },
            {
                "priority": 2,
                "action": "Check database slow query log",
                "reason": "Identify stuck queries",
                "risk": "LOW",
            },
        ],
        missing_data=[],
        overall_confidence=0.92,
    )

    msg = format_telegram_message(alert, report, ui_base_url="http://localhost:3000")

    assert "FIRING · HighErrorRate" in msg
    assert "<code>sample-service</code> · development" in msg
    assert "<b>Severity:</b> CRITICAL" in msg
    assert "Database connection pool exhaustion <b>(92%)</b>" in msg
    assert "1. Inspect active and waiting database connections" in msg
    assert "http://localhost:3000/alerts/alert-tg-1" in msg

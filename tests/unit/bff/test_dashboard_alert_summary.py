from __future__ import annotations

from types import SimpleNamespace

from k8s_incident_agent.bff.api import summarize_alerts


def _alert(status: str, severity: str) -> SimpleNamespace:
    return SimpleNamespace(status=status, severity=severity)


def test_severity_breakdown_counts_only_firing_alerts() -> None:
    alerts = [
        _alert("FIRING", "critical"),
        _alert("FIRING", "CRITICAL"),
        _alert("FIRING", "warning"),
        _alert("RESOLVED", "critical"),
        _alert("RESOLVED", "warning"),
    ]

    summary = summarize_alerts(alerts, total=12)

    assert summary == {"total": 12, "firing": 3, "critical": 2, "warning": 1}


def test_empty_alert_list_yields_zero_counts() -> None:
    assert summarize_alerts([], total=0) == {"total": 0, "firing": 0, "critical": 0, "warning": 0}

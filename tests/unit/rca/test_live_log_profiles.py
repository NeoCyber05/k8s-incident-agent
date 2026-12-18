from datetime import datetime, timezone

from k8s_incident_agent.alerts.domain import AlertRecord, AlertStatus
from k8s_incident_agent.rca import evidence
from k8s_incident_agent.rca.evidence import EvidenceCollector, LokiEvidenceClient
from k8s_incident_agent.rca.log_profiles import LogProfileRegistry, default_log_profiles_path, load_log_profiles, profile_from_mapping

TEMPLATES = {"error_logs": '{service="{service}", log_type="{log_type}"} | json'}


def custom_registry():
    builtin = load_log_profiles(default_log_profiles_path())
    custom = profile_from_mapping(
        {"log_type": "custom_json", "parser": "json", "field_mapping": {"message": "msg"}, "query_templates": TEMPLATES}
    )
    return LogProfileRegistry.merged(builtin, [custom], {"payment-service": "custom_json"})


def alert(service="payment-service"):
    return AlertRecord(
        id="alert-1",
        fingerprint="fp-1",
        alert_name="HighErrorRate",
        service=service,
        environment="production",
        severity="critical",
        status=AlertStatus.FIRING,
        starts_at=datetime(2026, 10, 11, tzinfo=timezone.utc),
        labels={},
        annotations={},
    )


def test_loki_client_reads_the_live_registry_on_every_access(monkeypatch):
    current = [load_log_profiles(default_log_profiles_path())]
    monkeypatch.setattr(evidence, "live_log_profiles", lambda: current[0])
    client = LokiEvidenceClient()
    assert client.registry.get("custom_json") is None
    current[0] = custom_registry()
    assert client.registry.get("custom_json") is not None


def test_pinned_registry_is_not_replaced(monkeypatch):
    pinned = load_log_profiles(default_log_profiles_path())
    monkeypatch.setattr(evidence, "live_log_profiles", custom_registry)
    client = LokiEvidenceClient(registry=pinned)
    assert client.registry is pinned
    collector = EvidenceCollector(registry=pinned)
    assert collector.registry is pinned and collector.loki_client.registry is pinned


def test_collector_selects_custom_binding_without_restart(monkeypatch):
    current = [load_log_profiles(default_log_profiles_path())]
    monkeypatch.setattr(evidence, "live_log_profiles", lambda: current[0])
    collector = EvidenceCollector()
    before = [binding.profile for binding in collector._select_log_bindings(alert())]
    assert "custom_json" not in before
    current[0] = custom_registry()
    after = [binding.profile for binding in collector._select_log_bindings(alert())]
    assert after == ["custom_json"]
    assert collector.loki_client.registry is current[0]

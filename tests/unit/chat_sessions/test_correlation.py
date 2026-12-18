"""Unit tests for deterministic alert-to-incident correlation policy."""

from k8s_incident_agent.chat_sessions.correlation import CorrelationInput, IncidentCorrelationPolicy
import pytest


def test_correlation_priority_is_explicit_then_benchmark_then_group_then_fingerprint():
    policy = IncidentCorrelationPolicy(use_alertmanager_group_key=True)
    explicit = CorrelationInput(
        fingerprint="fp-1",
        target_id="hotel-reservation",
        labels={"incident_id": "INC-42", "benchmark_run_id": "run-7"},
        alertmanager_group_key="{service=hotel}",
    )
    benchmark = CorrelationInput(
        fingerprint="fp-1",
        target_id="hotel-reservation",
        labels={"benchmark_run_id": "run-7"},
        alertmanager_group_key="{service=hotel}",
    )
    grouped = CorrelationInput(
        fingerprint="fp-1",
        target_id="hotel-reservation",
        labels={},
        alertmanager_group_key="{service=hotel}",
    )
    assert policy.key_for(explicit) == "external:hotel-reservation:INC-42"
    assert policy.key_for(benchmark) == "lab:hotel-reservation:run-7"
    assert policy.key_for(grouped) == "alertmanager:hotel-reservation:{service=hotel}"


def test_service_and_time_are_never_implicit_correlation_keys():
    policy = IncidentCorrelationPolicy(use_alertmanager_group_key=False)
    first = CorrelationInput("fp-1", "hotel-reservation", {}, None)
    second = CorrelationInput("fp-2", "hotel-reservation", {}, None)
    assert policy.key_for(first) == "fingerprint:hotel-reservation:fp-1"
    assert policy.key_for(second) == "fingerprint:hotel-reservation:fp-2"


def test_disabled_alertmanager_group_key_falls_back_to_fingerprint():
    policy = IncidentCorrelationPolicy(use_alertmanager_group_key=False)
    grouped = CorrelationInput(
        fingerprint="fp-1",
        target_id="hotel-reservation",
        labels={},
        alertmanager_group_key="{service=hotel}",
    )
    assert policy.key_for(grouped) == "fingerprint:hotel-reservation:fp-1"


def test_colon_escaping_in_target_and_source_values():
    policy = IncidentCorrelationPolicy(use_alertmanager_group_key=True)
    item = CorrelationInput(
        fingerprint="fp:with:colons",
        target_id="target:custom:id",
        labels={"incident_id": "INC:99"},
        alertmanager_group_key=None,
    )
    assert policy.key_for(item) == "external:target%3Acustom%3Aid:INC%3A99"

    without_inc = item.without_label("incident_id")
    assert policy.key_for(without_inc) == "fingerprint:target%3Acustom%3Aid:fp%3Awith%3Acolons"


def test_without_label_and_without_labels_helpers():
    item = CorrelationInput(
        fingerprint="fp-1",
        target_id="hotel-reservation",
        labels={"incident_id": "INC-1", "benchmark_run_id": "run-2", "extra": "val"},
    )
    single_removed = item.without_label("incident_id")
    assert "incident_id" not in single_removed.labels
    assert "benchmark_run_id" in single_removed.labels
    assert "extra" in single_removed.labels

    multi_removed = item.without_labels("incident_id", "benchmark_run_id")
    assert "incident_id" not in multi_removed.labels
    assert "benchmark_run_id" not in multi_removed.labels
    assert "extra" in multi_removed.labels


def test_blank_fingerprint_raises_value_error():
    policy = IncidentCorrelationPolicy()
    with pytest.raises(ValueError, match="fingerprint"):
        CorrelationInput("   ", "hotel-reservation")

    with pytest.raises(ValueError, match="fingerprint"):
        policy.key_for(CorrelationInput("", "hotel-reservation"))


def test_topology_scope_ranks_after_explicit_and_benchmark_before_group_key():
    policy = IncidentCorrelationPolicy(use_alertmanager_group_key=True)
    scoped = CorrelationInput(
        fingerprint="fp-1",
        target_id="its-traffic-network",
        labels={},
        alertmanager_group_key="{site=nga-tu-so}",
        topology_scope="nga-tu-so",
    )
    assert policy.key_for(scoped) == "topology:its-traffic-network:nga-tu-so"
    explicit = CorrelationInput(
        "fp-1", "its-traffic-network", {"incident_id": "INC-1"}, None, topology_scope="nga-tu-so"
    )
    assert policy.key_for(explicit) == "external:its-traffic-network:INC-1"
    blank = CorrelationInput("fp-1", "its-traffic-network", {}, None, topology_scope="  ")
    assert policy.key_for(blank) == "fingerprint:its-traffic-network:fp-1"

from dataclasses import FrozenInstanceError
from datetime import datetime, timezone

import pytest

from k8s_incident_agent.agent.gala.identity import CanonicalIdentityResolver
from k8s_incident_agent.agent.gala.models import (
    IncidentSnapshot,
    MetricSeries,
    ModalityScore,
    ServiceKey,
)


def test_aliases_resolve_to_one_canonical_service() -> None:
    resolver = CanonicalIdentityResolver(
        target_id="hotel-reservation",
        environment="benchmark",
        namespace="test-hotel-reservation",
        aliases={"hotel-geo-service": "geo"},
    )

    result = resolver.resolve("hotel-geo-service")

    assert result.service == ServiceKey(
        "hotel-reservation", "benchmark", "test-hotel-reservation", "geo"
    )
    assert result.ambiguous is False
    assert resolver.resolve("geo").service == result.service


def test_ambiguous_alias_is_reported_without_creating_a_service_key() -> None:
    resolver = CanonicalIdentityResolver(
        target_id="hotel-reservation",
        environment="benchmark",
        namespace="test-hotel-reservation",
        aliases={"shared-name": ("geo", "search")},
    )

    result = resolver.resolve("shared-name")

    assert result.service is None
    assert result.ambiguous is True
    assert result.reason


def test_casefold_colliding_alias_keys_preserve_ambiguity() -> None:
    resolver = CanonicalIdentityResolver(
        target_id="hotel-reservation",
        environment="benchmark",
        namespace="test-hotel-reservation",
        aliases={"shared-name": "svc-a", "SHARED-NAME": "svc-b"},
    )

    result = resolver.resolve("shared-name")

    assert result.service is None
    assert result.ambiguous is True
    assert result.reason == "ambiguous_service_identity"


def test_identity_resolution_uses_exact_normalized_names_only() -> None:
    resolver = CanonicalIdentityResolver(
        target_id="hotel-reservation",
        environment="benchmark",
        namespace="test-hotel-reservation",
        aliases={"hotel-geo-service": "geo"},
    )

    assert resolver.resolve(" HOTEL-GEO-SERVICE ").service == ServiceKey(
        "hotel-reservation", "benchmark", "test-hotel-reservation", "geo"
    )
    unknown = resolver.resolve("geo-service")
    assert unknown.service is None
    assert unknown.ambiguous is False


def test_snapshot_collections_are_canonical_and_snapshot_is_frozen() -> None:
    later_key = ServiceKey("hotel-reservation", "benchmark", "test-hotel-reservation", "search")
    earlier_key = ServiceKey("hotel-reservation", "benchmark", "test-hotel-reservation", "geo")
    metrics = (
        MetricSeries("search-series", later_key, "requests", (), (), "ev-search"),
        MetricSeries("geo-series", earlier_key, "requests", (), (), "ev-geo"),
    )
    now = datetime(2026, 9, 22, tzinfo=timezone.utc)

    snapshot = IncidentSnapshot(
        snapshot_id="snapshot-1",
        alert_id="alert-1",
        target_id="hotel-reservation",
        environment="benchmark",
        namespace="test-hotel-reservation",
        window_start=now,
        window_end=now,
        tau=None,
        metrics=metrics,
        logs=(),
        traces=(),
        registry_dependencies=(),
        base_evidence_ids=("ev-z", "ev-a"),
        unavailable_sources=(),
    )

    assert [series.service.service_name for series in snapshot.metrics] == ["geo", "search"]
    assert snapshot.base_evidence_ids == ("ev-a", "ev-z")
    with pytest.raises(FrozenInstanceError):
        snapshot.namespace = "other"  # type: ignore[misc]


def test_modality_score_rejects_non_finite_values() -> None:
    service = ServiceKey("hotel-reservation", "benchmark", "test-hotel-reservation", "geo")

    with pytest.raises(ValueError):
        ModalityScore(service, float("nan"), 1, (), {})

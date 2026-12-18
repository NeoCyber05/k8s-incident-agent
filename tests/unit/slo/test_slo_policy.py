from __future__ import annotations

import pytest
from pydantic import ValidationError

from k8s_incident_agent.lab.application_catalog import SloPolicy, load_configured_application_catalog


def test_defaults_are_conservative() -> None:
    policy = SloPolicy()
    assert policy.availability_objective == 0.99
    assert policy.latency_objective == 0.95
    assert policy.latency_p95_ms == 500
    assert policy.compliance_window == "24h"


def test_configured_applications_declare_their_targets() -> None:
    catalog = load_configured_application_catalog()
    hotel = catalog.get("hotel-reservation").slo
    assert (hotel.availability_objective, hotel.latency_p95_ms) == (0.99, 300)
    assert catalog.get("social-network").slo.latency_p95_ms == 500


@pytest.mark.parametrize("field", ["availability_objective", "latency_objective"])
@pytest.mark.parametrize("objective", [0.5, 1.0, float("nan"), float("inf"), "0.99", True])
def test_objective_must_be_strict_and_leave_an_error_budget(field: str, objective: object) -> None:
    with pytest.raises(ValidationError):
        SloPolicy(**{field: objective})


@pytest.mark.parametrize("threshold", [0, 60_001, 300.5, "300", True])
def test_latency_threshold_must_be_bounded_integer(threshold: object) -> None:
    with pytest.raises(ValidationError):
        SloPolicy(latency_p95_ms=threshold)


def test_policy_is_frozen_and_rejects_unknown_configuration() -> None:
    with pytest.raises(ValidationError):
        SloPolicy(compliance_window="30d")
    with pytest.raises(ValidationError):
        SloPolicy(unknown_target=0.99)
    with pytest.raises(ValidationError):
        SloPolicy().latency_p95_ms = 300


def test_application_without_explicit_policy_keeps_defaults() -> None:
    app = load_configured_application_catalog().get("hotel-reservation")
    assert type(app).model_validate(app.model_dump(exclude={"slo"})).slo == SloPolicy()

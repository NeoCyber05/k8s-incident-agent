from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from k8s_incident_agent.providers import (
    InvocationContext,
    ProviderCapability,
    ProviderConnection,
    ProviderError,
    ProviderErrorCode,
    ProviderManifest,
    ProviderResult,
)
from k8s_incident_agent.providers.security import EncryptedPayload


def test_provider_contracts_are_typed_strict_and_immutable() -> None:
    context = InvocationContext(
        invocation_id="inv-123",
        correlation_id="rca-456",
        deadline_at=datetime.now(timezone.utc) + timedelta(seconds=30),
    )
    result = ProviderResult[str](
        provider_id="prometheus",
        value="healthy",
        latency_ms=12,
    )

    assert context.remaining_seconds() > 0
    assert result.value == "healthy"
    with pytest.raises(ValidationError):
        ProviderResult[str](
            provider_id="prometheus",
            value="healthy",
            latency_ms="12",  # type: ignore[arg-type]
        )
    with pytest.raises(ValidationError):
        context.invocation_id = "changed"


def test_provider_error_exposes_only_safe_structured_metadata() -> None:
    error = ProviderError(
        provider_id="loki",
        code=ProviderErrorCode.UNAVAILABLE,
        message="provider request failed",
        retryable=True,
        metadata={"endpoint": "loki.internal", "api_token": "do-not-leak"},
    )

    assert str(error) == "provider request failed"
    assert error.retryable is True
    assert error.redacted_metadata == {
        "endpoint": "loki.internal",
        "api_token": "[REDACTED]",
    }
    assert "do-not-leak" not in repr(error)


def test_provider_capability_wire_values_match_control_plane_protocol() -> None:
    assert {capability.value for capability in ProviderCapability} == {
        "health.check",
        "metrics.query_range",
        "logs.query_range",
        "notify.telegram.send",
        "notify.oncall.send",
    }


def test_provider_error_code_wire_values_match_control_plane_protocol() -> None:
    assert {code.value for code in ProviderErrorCode} == {
        "invalid_config",
        "auth_failed",
        "unavailable",
        "timeout",
        "rate_limited",
        "protocol_mismatch",
        "disabled",
        "not_installed",
        "dependency_failed",
        "internal",
    }


def test_manifest_and_connection_publish_redacted_validated_metadata() -> None:
    manifest = ProviderManifest(
        provider_id="prometheus",
        display_name="Prometheus",
        version="1.0",
        protocol_version="1.0",
        artifact_digest="sha256:provider-artifact-digest",
        artifact_signature="ed25519:provider-artifact-signature",
        dependency_lock={"python": "sha256:uv-lock-digest"},
        capabilities=frozenset(
            {
                ProviderCapability.HEALTH_CHECK,
                ProviderCapability.METRICS_QUERY_RANGE,
            }
        ),
        configuration_schema={"type": "object"},
        secret_fields=frozenset({"bearer_token"}),
    )
    connection = ProviderConnection(
        connection_id="prometheus-prod",
        provider_id=manifest.provider_id,
        display_name="Production Prometheus",
        parameters={
            "url": "https://prometheus.internal",
            "nested": {"authorization": "Bearer do-not-publish"},
        },
        encrypted_secrets={
            "bearer_token": EncryptedPayload(
                key_version="v2",
                nonce_b64="MDEyMzQ1Njc4OTAx",
                ciphertext_b64="YXV0aGVudGljYXRlZC1jaXBoZXJ0ZXh0",
            )
        },
    )

    public = connection.public_metadata()
    assert public["provider_id"] == "prometheus"
    assert public["secrets"] == {
        "bearer_token": {
            "algorithm": "AES-256-GCM",
            "key_version": "v2",
            "ciphertext_bytes": 24,
        }
    }
    assert "ciphertext_b64" not in str(public)
    assert "nonce_b64" not in str(public)
    assert "do-not-publish" not in str(public)
    assert public["parameters"]["nested"]["authorization"] == "[REDACTED]"

    with pytest.raises(ValidationError):
        ProviderManifest(
            provider_id="Prometheus with spaces",
            display_name="Prometheus",
            version="1.0",
            protocol_version="1.0",
            artifact_digest="sha256:provider-artifact-digest",
            artifact_signature="ed25519:provider-artifact-signature",
            dependency_lock={"python": "sha256:uv-lock-digest"},
            capabilities=frozenset(),
            configuration_schema={},
        )


def test_provider_manifest_requires_signed_bundle_metadata() -> None:
    with pytest.raises(ValidationError) as exc_info:
        ProviderManifest(
            provider_id="prometheus",
            display_name="Prometheus",
            version="1.0",
            capabilities=frozenset({ProviderCapability.METRICS_QUERY_RANGE}),
            configuration_schema={"type": "object"},
        )

    missing_fields = {error["loc"][0] for error in exc_info.value.errors()}
    assert missing_fields == {
        "protocol_version",
        "artifact_digest",
        "artifact_signature",
        "dependency_lock",
    }


def test_provider_manifest_dependency_lock_is_strictly_typed() -> None:
    with pytest.raises(ValidationError):
        ProviderManifest(
            provider_id="prometheus",
            display_name="Prometheus",
            version="1.0",
            protocol_version="1.0",
            artifact_digest="sha256:provider-artifact-digest",
            artifact_signature="ed25519:provider-artifact-signature",
            dependency_lock={"python": 123},  # type: ignore[dict-item]
            capabilities=frozenset({ProviderCapability.METRICS_QUERY_RANGE}),
            configuration_schema={"type": "object"},
        )

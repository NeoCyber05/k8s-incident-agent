import pytest
from pydantic import ValidationError

from k8s_incident_agent.integrations.schemas import (
    ConnectionCreateRequest,
    ConnectionUpdateRequest,
    InstallOperationRequest,
)


def test_connection_request_rejects_secrets_in_public_configuration() -> None:
    with pytest.raises(ValidationError, match="public configuration contains a sensitive field"):
        ConnectionCreateRequest(
            connection_id="prometheus-prod",
            provider_id="prometheus",
            display_name="Production Prometheus",
            parameters={
                "url": "https://prometheus.internal",
                "nested": {"authorization": "Bearer plaintext-must-not-be-stored"},
            },
        )


def test_connection_request_accepts_versioned_encrypted_secret_envelopes() -> None:
    request = ConnectionCreateRequest(
        connection_id="prometheus-prod",
        provider_id="prometheus",
        display_name="Production Prometheus",
        parameters={"url": "https://prometheus.internal"},
        encrypted_secrets={
            "bearer_token": {
                "algorithm": "AES-256-GCM",
                "key_version": "v2",
                "nonce_b64": "MDEyMzQ1Njc4OTAx",
                "ciphertext_b64": "YXV0aGVudGljYXRlZC1jaXBoZXJ0ZXh0",
            }
        },
    )

    assert request.encrypted_secrets["bearer_token"].key_version == "v2"


def test_install_request_rejects_a_version_that_cannot_fit_persistence() -> None:
    with pytest.raises(ValidationError):
        InstallOperationRequest(version="v" * 65, idempotency_key="install-v-too-long")


@pytest.mark.parametrize("field", ["display_name", "enabled", "parameters", "encrypted_secrets"])
def test_connection_update_rejects_null_for_an_explicit_field(field: str) -> None:
    with pytest.raises(ValidationError, match="must not be null"):
        ConnectionUpdateRequest(**{field: None})

"""Strict provider manifest and connection schemas."""

from __future__ import annotations

from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from k8s_incident_agent.providers.contracts import ProviderCapability, redact_provider_metadata
from k8s_incident_agent.providers.security import EncryptedPayload


Identifier = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=1,
        max_length=128,
        pattern=r"^[a-z][a-z0-9_]*(?:[.-][a-z0-9_]+)*$",
    ),
]
NonBlankString = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class _FrozenSchema(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)


class ProviderManifest(_FrozenSchema):
    provider_id: Identifier
    display_name: NonBlankString
    version: NonBlankString
    protocol_version: NonBlankString
    artifact_digest: NonBlankString
    artifact_signature: NonBlankString
    dependency_lock: dict[Identifier, NonBlankString]
    capabilities: frozenset[ProviderCapability]
    configuration_schema: dict[str, Any]
    secret_fields: frozenset[Identifier] = frozenset()


class ProviderConnection(_FrozenSchema):
    connection_id: Identifier
    provider_id: Identifier
    display_name: NonBlankString
    enabled: bool = True
    parameters: dict[str, Any] = Field(default_factory=dict)
    encrypted_secrets: dict[Identifier, EncryptedPayload] = Field(
        default_factory=dict,
        repr=False,
    )

    def public_metadata(self) -> dict[str, Any]:
        return {
            "connection_id": self.connection_id,
            "provider_id": self.provider_id,
            "display_name": self.display_name,
            "enabled": self.enabled,
            "parameters": redact_provider_metadata(self.parameters),
            "secrets": {
                name: encrypted.redacted_metadata()
                for name, encrypted in sorted(self.encrypted_secrets.items())
            },
        }

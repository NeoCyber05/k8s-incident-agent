"""Validated public HTTP schemas for integration management."""

from __future__ import annotations

from datetime import datetime
from enum import Enum
import re
from typing import Annotated, Any, Mapping

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

from k8s_incident_agent.providers.contracts import ProviderCapability
from k8s_incident_agent.providers.schemas import Identifier
from k8s_incident_agent.providers.security import EncryptedPayload


NonBlank = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=256)]
VersionString = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
IdempotencyKey = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]
_SENSITIVE_FIELD = re.compile(
    r"(?:authorization|api[-_]?key|cookie|credential|password|secret|token)",
    re.IGNORECASE,
)


class OperationType(str, Enum):
    INSTALL = "INSTALL"
    UPGRADE = "UPGRADE"
    ROLLBACK = "ROLLBACK"
    DISABLE = "DISABLE"
    TEST_CONNECTION = "TEST_CONNECTION"


class OperationStatus(str, Enum):
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


def _find_sensitive_key(value: Any) -> str | None:
    if isinstance(value, Mapping):
        for key, item in value.items():
            if _SENSITIVE_FIELD.search(str(key)):
                return str(key)
            nested = _find_sensitive_key(item)
            if nested:
                return nested
    elif isinstance(value, (list, tuple)):
        for item in value:
            nested = _find_sensitive_key(item)
            if nested:
                return nested
    return None


class PublicRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


class InstallOperationRequest(PublicRequest):
    version: VersionString
    idempotency_key: IdempotencyKey


class DisableOperationRequest(PublicRequest):
    idempotency_key: IdempotencyKey


class TestConnectionRequest(PublicRequest):
    idempotency_key: IdempotencyKey


class ConnectionCreateRequest(PublicRequest):
    connection_id: Identifier
    provider_id: Identifier
    display_name: NonBlank
    enabled: bool = True
    parameters: dict[str, Any] = Field(default_factory=dict)
    encrypted_secrets: dict[Identifier, EncryptedPayload] = Field(default_factory=dict, repr=False)

    @field_validator("parameters")
    @classmethod
    def public_configuration_must_not_contain_secrets(cls, value: dict[str, Any]) -> dict[str, Any]:
        key = _find_sensitive_key(value)
        if key:
            raise ValueError(f"public configuration contains a sensitive field: {key}")
        return value


class ConnectionUpdateRequest(PublicRequest):
    display_name: NonBlank | None = None
    enabled: bool | None = None
    parameters: dict[str, Any] | None = None
    encrypted_secrets: dict[Identifier, EncryptedPayload] | None = Field(default=None, repr=False)

    @field_validator("parameters")
    @classmethod
    def public_configuration_must_not_contain_secrets(
        cls,
        value: dict[str, Any] | None,
    ) -> dict[str, Any] | None:
        key = _find_sensitive_key(value)
        if key:
            raise ValueError(f"public configuration contains a sensitive field: {key}")
        return value

    @model_validator(mode="after")
    def explicit_fields_must_not_be_null(self) -> "ConnectionUpdateRequest":
        null_fields = sorted(
            field for field in self.model_fields_set if getattr(self, field) is None
        )
        if null_fields:
            raise ValueError(f"explicit update fields must not be null: {', '.join(null_fields)}")
        return self


class BindingUpdateRequest(PublicRequest):
    connection_id: Identifier


class CatalogEntryResponse(BaseModel):
    provider_id: str
    version: str
    display_name: str
    protocol_version: str
    artifact_digest: str
    capabilities: list[ProviderCapability]
    configuration_schema: dict[str, Any]
    secret_fields: list[str]


class ConnectionResponse(BaseModel):
    connection_id: str
    provider_id: str
    display_name: str
    enabled: bool
    status: str
    parameters: dict[str, Any]
    secrets: dict[str, dict[str, Any]]
    last_tested_at: datetime | None
    created_at: datetime
    updated_at: datetime


class BindingResponse(BaseModel):
    capability: ProviderCapability
    provider_id: str
    connection_id: str
    active: bool
    updated_at: datetime


class OperationAcceptedResponse(BaseModel):
    operation_id: str
    operation_type: OperationType
    status: OperationStatus


class OperationResponse(OperationAcceptedResponse):
    provider_id: str
    connection_id: str | None
    target_version: str | None
    result_metadata: dict[str, Any]
    error_code: str | None
    error_message: str | None
    created_at: datetime
    updated_at: datetime
    started_at: datetime | None
    completed_at: datetime | None


class AuditEventResponse(BaseModel):
    event_id: str
    actor: str
    action: str
    resource_type: str
    resource_id: str
    operation_id: str | None
    outcome: str
    details: dict[str, Any]
    created_at: datetime


class HealthResponse(BaseModel):
    status: str
    queued_operations: int
    installed_providers: int
    enabled_connections: int

"""Pure dataclass models for the single-workspace integration control plane (SQL-free)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

__all__ = [
    "ProviderCatalogEntryModel",
    "ProviderInstallationModel",
    "ProviderConnectionModel",
    "ProviderBindingModel",
    "ProviderOperationModel",
    "ProviderAuditEventModel",
]


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class ProviderCatalogEntryModel:
    provider_id: str
    version: str
    display_name: str
    protocol_version: str
    artifact_digest: str
    artifact_signature: str
    dependency_lock: dict[str, str] = field(default_factory=dict)
    capabilities: list[str] = field(default_factory=list)
    configuration_schema: dict[str, Any] = field(default_factory=dict)
    secret_fields: list[str] = field(default_factory=list)
    created_at: datetime = field(default_factory=utc_now)
    updated_at: datetime = field(default_factory=utc_now)


@dataclass
class ProviderInstallationModel:
    provider_id: str
    installed_version: str | None = None
    desired_version: str | None = None
    previous_version: str | None = None
    status: str = "INSTALLED"
    enabled: bool = False
    last_error_code: str | None = None
    last_error_message: str | None = None
    created_at: datetime = field(default_factory=utc_now)
    updated_at: datetime = field(default_factory=utc_now)


@dataclass
class ProviderConnectionModel:
    id: str
    provider_id: str
    display_name: str
    enabled: bool = True
    status: str = "UNKNOWN"
    parameters: dict[str, Any] = field(default_factory=dict)
    encrypted_secrets: dict[str, dict[str, Any]] = field(default_factory=dict)
    secret_metadata: dict[str, dict[str, Any]] = field(default_factory=dict)
    last_tested_at: datetime | None = None
    created_at: datetime = field(default_factory=utc_now)
    updated_at: datetime = field(default_factory=utc_now)


@dataclass
class ProviderBindingModel:
    id: str
    capability: str
    provider_id: str
    connection_id: str
    active: bool = True
    created_at: datetime = field(default_factory=utc_now)
    updated_at: datetime = field(default_factory=utc_now)


@dataclass
class ProviderOperationModel:
    id: str
    operation_type: str
    resource_key: str
    provider_id: str
    connection_id: str | None = None
    target_version: str | None = None
    idempotency_key: str = ""
    status: str = "QUEUED"
    request_payload: dict[str, Any] = field(default_factory=dict)
    result_metadata: dict[str, Any] = field(default_factory=dict)
    error_code: str | None = None
    error_message: str | None = None
    created_at: datetime = field(default_factory=utc_now)
    updated_at: datetime = field(default_factory=utc_now)
    started_at: datetime | None = None
    completed_at: datetime | None = None


@dataclass
class ProviderAuditEventModel:
    id: str
    actor: str
    action: str
    resource_type: str
    resource_id: str
    operation_id: str | None = None
    outcome: str = "SUCCESS"
    details: dict[str, Any] = field(default_factory=dict)
    created_at: datetime = field(default_factory=utc_now)

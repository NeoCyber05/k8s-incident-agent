"""MongoDB document serializers, deserializers, and DTOs for integration control plane."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any


def _ensure_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


@dataclass
class ProviderCatalogEntryDTO:
    provider_id: str
    version: str
    display_name: str
    protocol_version: str
    artifact_digest: str
    artifact_signature: str
    dependency_lock: dict[str, str]
    capabilities: list[str]
    configuration_schema: dict[str, Any]
    secret_fields: list[str]
    created_at: datetime
    updated_at: datetime


@dataclass
class ProviderInstallationDTO:
    provider_id: str
    installed_version: str | None
    desired_version: str | None
    previous_version: str | None
    status: str
    enabled: bool
    created_at: datetime
    updated_at: datetime
    last_error_code: str | None = None
    last_error_message: str | None = None


@dataclass
class ProviderConnectionDTO:
    id: str
    provider_id: str
    display_name: str
    enabled: bool
    status: str
    parameters: dict[str, Any]
    encrypted_secrets: dict[str, dict[str, Any]]
    secret_metadata: dict[str, dict[str, Any]]
    created_at: datetime
    updated_at: datetime
    last_tested_at: datetime | None = None


@dataclass
class ProviderBindingDTO:
    id: str
    capability: str
    provider_id: str
    connection_id: str
    active: bool
    created_at: datetime
    updated_at: datetime


@dataclass
class ProviderOperationDTO:
    id: str
    operation_type: str
    resource_key: str
    provider_id: str
    connection_id: str | None
    target_version: str | None
    idempotency_key: str
    status: str
    request_payload: dict[str, Any]
    result_metadata: dict[str, Any]
    created_at: datetime
    updated_at: datetime
    error_code: str | None = None
    error_message: str | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None


@dataclass
class ProviderAuditEventDTO:
    id: str
    actor: str
    action: str
    resource_type: str
    resource_id: str
    outcome: str
    details: dict[str, Any]
    created_at: datetime
    operation_id: str | None = None


# -----------------------------------------------------------------------------
# Document converters
# -----------------------------------------------------------------------------

def catalog_key(provider_id: str, version: str) -> str:
    return f"{provider_id}:{version}"


def catalog_to_document(
    *,
    provider_id: str,
    version: str,
    display_name: str,
    protocol_version: str,
    artifact_digest: str,
    artifact_signature: str,
    dependency_lock: dict[str, str],
    capabilities: list[str],
    configuration_schema: dict[str, Any],
    secret_fields: list[str],
    created_at: datetime | None = None,
    updated_at: datetime | None = None,
) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    return {
        "_id": catalog_key(provider_id, version),
        "provider_id": str(provider_id),
        "version": str(version),
        "display_name": str(display_name),
        "protocol_version": str(protocol_version),
        "artifact_digest": str(artifact_digest),
        "artifact_signature": str(artifact_signature),
        "dependency_lock": dict(dependency_lock),
        "capabilities": list(capabilities),
        "configuration_schema": dict(configuration_schema),
        "secret_fields": list(secret_fields),
        "created_at": _ensure_utc(created_at or now),
        "updated_at": _ensure_utc(updated_at or now),
    }


def catalog_from_document(doc: dict[str, Any]) -> ProviderCatalogEntryDTO:
    return ProviderCatalogEntryDTO(
        provider_id=str(doc["provider_id"]),
        version=str(doc["version"]),
        display_name=str(doc["display_name"]),
        protocol_version=str(doc["protocol_version"]),
        artifact_digest=str(doc["artifact_digest"]),
        artifact_signature=str(doc["artifact_signature"]),
        dependency_lock=dict(doc.get("dependency_lock", {})),
        capabilities=list(doc.get("capabilities", [])),
        configuration_schema=dict(doc.get("configuration_schema", {})),
        secret_fields=list(doc.get("secret_fields", [])),
        created_at=_ensure_utc(doc.get("created_at")),  # type: ignore[arg-type]
        updated_at=_ensure_utc(doc.get("updated_at")),  # type: ignore[arg-type]
    )


def installation_to_document(
    *,
    provider_id: str,
    installed_version: str | None,
    desired_version: str | None,
    previous_version: str | None,
    status: str,
    enabled: bool,
    last_error_code: str | None = None,
    last_error_message: str | None = None,
    created_at: datetime | None = None,
    updated_at: datetime | None = None,
) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    return {
        "_id": str(provider_id),
        "provider_id": str(provider_id),
        "installed_version": installed_version,
        "desired_version": desired_version,
        "previous_version": previous_version,
        "status": str(status),
        "enabled": bool(enabled),
        "last_error_code": last_error_code,
        "last_error_message": last_error_message,
        "created_at": _ensure_utc(created_at or now),
        "updated_at": _ensure_utc(updated_at or now),
    }


def installation_from_document(doc: dict[str, Any]) -> ProviderInstallationDTO:
    return ProviderInstallationDTO(
        provider_id=str(doc.get("provider_id") or doc["_id"]),
        installed_version=doc.get("installed_version"),
        desired_version=doc.get("desired_version"),
        previous_version=doc.get("previous_version"),
        status=str(doc["status"]),
        enabled=bool(doc.get("enabled", False)),
        last_error_code=doc.get("last_error_code"),
        last_error_message=doc.get("last_error_message"),
        created_at=_ensure_utc(doc.get("created_at")),  # type: ignore[arg-type]
        updated_at=_ensure_utc(doc.get("updated_at")),  # type: ignore[arg-type]
    )


def connection_to_document(
    *,
    id: str,
    provider_id: str,
    display_name: str,
    enabled: bool,
    status: str,
    parameters: dict[str, Any],
    encrypted_secrets: dict[str, dict[str, Any]],
    secret_metadata: dict[str, dict[str, Any]],
    last_tested_at: datetime | None = None,
    created_at: datetime | None = None,
    updated_at: datetime | None = None,
) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    return {
        "_id": str(id),
        "provider_id": str(provider_id),
        "display_name": str(display_name),
        "enabled": bool(enabled),
        "status": str(status),
        "parameters": dict(parameters),
        "encrypted_secrets": dict(encrypted_secrets),
        "secret_metadata": dict(secret_metadata),
        "last_tested_at": _ensure_utc(last_tested_at),
        "created_at": _ensure_utc(created_at or now),
        "updated_at": _ensure_utc(updated_at or now),
    }


def connection_from_document(doc: dict[str, Any]) -> ProviderConnectionDTO:
    return ProviderConnectionDTO(
        id=str(doc["_id"]),
        provider_id=str(doc["provider_id"]),
        display_name=str(doc["display_name"]),
        enabled=bool(doc.get("enabled", True)),
        status=str(doc.get("status", "UNKNOWN")),
        parameters=dict(doc.get("parameters", {})),
        encrypted_secrets=dict(doc.get("encrypted_secrets", {})),
        secret_metadata=dict(doc.get("secret_metadata", {})),
        last_tested_at=_ensure_utc(doc.get("last_tested_at")),
        created_at=_ensure_utc(doc.get("created_at")),  # type: ignore[arg-type]
        updated_at=_ensure_utc(doc.get("updated_at")),  # type: ignore[arg-type]
    )


def binding_to_document(
    *,
    id: str,
    capability: str,
    provider_id: str,
    connection_id: str,
    active: bool,
    created_at: datetime | None = None,
    updated_at: datetime | None = None,
) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    return {
        "_id": str(id),
        "capability": str(capability),
        "provider_id": str(provider_id),
        "connection_id": str(connection_id),
        "active": bool(active),
        "created_at": _ensure_utc(created_at or now),
        "updated_at": _ensure_utc(updated_at or now),
    }


def binding_from_document(doc: dict[str, Any]) -> ProviderBindingDTO:
    return ProviderBindingDTO(
        id=str(doc["_id"]),
        capability=str(doc["capability"]),
        provider_id=str(doc["provider_id"]),
        connection_id=str(doc["connection_id"]),
        active=bool(doc.get("active", True)),
        created_at=_ensure_utc(doc.get("created_at")),  # type: ignore[arg-type]
        updated_at=_ensure_utc(doc.get("updated_at")),  # type: ignore[arg-type]
    )


def operation_to_document(
    *,
    id: str,
    operation_type: str,
    resource_key: str,
    provider_id: str,
    connection_id: str | None,
    target_version: str | None,
    idempotency_key: str,
    status: str,
    request_payload: dict[str, Any],
    result_metadata: dict[str, Any],
    error_code: str | None = None,
    error_message: str | None = None,
    created_at: datetime | None = None,
    updated_at: datetime | None = None,
    started_at: datetime | None = None,
    completed_at: datetime | None = None,
) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    return {
        "_id": str(id),
        "operation_type": str(operation_type),
        "resource_key": str(resource_key),
        "provider_id": str(provider_id),
        "connection_id": str(connection_id) if connection_id else None,
        "target_version": target_version,
        "idempotency_key": str(idempotency_key),
        "status": str(status),
        "request_payload": dict(request_payload),
        "result_metadata": dict(result_metadata),
        "error_code": error_code,
        "error_message": error_message,
        "created_at": _ensure_utc(created_at or now),
        "updated_at": _ensure_utc(updated_at or now),
        "started_at": _ensure_utc(started_at),
        "completed_at": _ensure_utc(completed_at),
    }


def operation_from_document(doc: dict[str, Any]) -> ProviderOperationDTO:
    return ProviderOperationDTO(
        id=str(doc["_id"]),
        operation_type=str(doc["operation_type"]),
        resource_key=str(doc["resource_key"]),
        provider_id=str(doc["provider_id"]),
        connection_id=doc.get("connection_id"),
        target_version=doc.get("target_version"),
        idempotency_key=str(doc["idempotency_key"]),
        status=str(doc["status"]),
        request_payload=dict(doc.get("request_payload", {})),
        result_metadata=dict(doc.get("result_metadata", {})),
        error_code=doc.get("error_code"),
        error_message=doc.get("error_message"),
        created_at=_ensure_utc(doc.get("created_at")),  # type: ignore[arg-type]
        updated_at=_ensure_utc(doc.get("updated_at")),  # type: ignore[arg-type]
        started_at=_ensure_utc(doc.get("started_at")),
        completed_at=_ensure_utc(doc.get("completed_at")),
    )


def audit_event_to_document(
    *,
    id: str,
    actor: str,
    action: str,
    resource_type: str,
    resource_id: str,
    outcome: str,
    details: dict[str, Any],
    operation_id: str | None = None,
    created_at: datetime | None = None,
) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    return {
        "_id": str(id),
        "actor": str(actor),
        "action": str(action),
        "resource_type": str(resource_type),
        "resource_id": str(resource_id),
        "operation_id": str(operation_id) if operation_id else None,
        "outcome": str(outcome),
        "details": dict(details),
        "created_at": _ensure_utc(created_at or now),
    }


def audit_event_from_document(doc: dict[str, Any]) -> ProviderAuditEventDTO:
    return ProviderAuditEventDTO(
        id=str(doc["_id"]),
        actor=str(doc["actor"]),
        action=str(doc["action"]),
        resource_type=str(doc["resource_type"]),
        resource_id=str(doc["resource_id"]),
        operation_id=doc.get("operation_id"),
        outcome=str(doc["outcome"]),
        details=dict(doc.get("details", {})),
        created_at=_ensure_utc(doc.get("created_at")),  # type: ignore[arg-type]
    )

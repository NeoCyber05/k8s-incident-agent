"""MongoDB document serializers and factories for LLM configuration."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any


def _ensure_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def llm_settings_to_document(
    *,
    id: int = 1,
    revision: int,
    provider: str,
    base_url: str | None,
    model: str,
    timeout_seconds: float,
    encrypted_api_key: dict[str, Any] | None,
    api_key_hint: str | None,
    updated_at: datetime | None = None,
) -> dict[str, Any]:
    now = updated_at or datetime.now(timezone.utc)
    return {
        "_id": id,
        "revision": int(revision),
        "provider": str(provider),
        "base_url": base_url,
        "model": str(model),
        "timeout_seconds": float(timeout_seconds),
        "encrypted_api_key": encrypted_api_key,
        "api_key_hint": api_key_hint,
        "updated_at": _ensure_utc(now),
    }


def llm_settings_from_document(doc: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": int(doc["_id"]),
        "revision": int(doc.get("revision", 0)),
        "provider": str(doc["provider"]),
        "base_url": doc.get("base_url"),
        "model": str(doc["model"]),
        "timeout_seconds": float(doc.get("timeout_seconds", 60.0)),
        "encrypted_api_key": doc.get("encrypted_api_key"),
        "api_key_hint": doc.get("api_key_hint"),
        "updated_at": _ensure_utc(doc.get("updated_at")),
    }


def llm_connection_to_document(
    *,
    id: str,
    name: str,
    provider: str,
    base_url: str | None,
    model: str,
    timeout_seconds: float,
    encrypted_api_key: dict[str, Any] | None,
    api_key_hint: str | None,
    enabled: bool = True,
    revision: int = 1,
    last_test: dict[str, Any] | None = None,
    model_catalog: dict[str, Any] | None = None,
    created_at: datetime | None = None,
    updated_at: datetime | None = None,
) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    return {
        "_id": str(id),
        "name": str(name),
        "provider": str(provider),
        "base_url": base_url,
        "model": str(model),
        "timeout_seconds": float(timeout_seconds),
        "encrypted_api_key": encrypted_api_key,
        "api_key_hint": api_key_hint,
        "enabled": bool(enabled),
        "revision": int(revision),
        "last_test": last_test,
        "model_catalog": model_catalog,
        "created_at": _ensure_utc(created_at or now),
        "updated_at": _ensure_utc(updated_at or now),
    }


def llm_connection_from_document(doc: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(doc["_id"]),
        "name": str(doc["name"]),
        "provider": str(doc["provider"]),
        "base_url": doc.get("base_url"),
        "model": str(doc["model"]),
        "timeout_seconds": float(doc.get("timeout_seconds", 60.0)),
        "encrypted_api_key": doc.get("encrypted_api_key"),
        "api_key_hint": doc.get("api_key_hint"),
        "enabled": bool(doc.get("enabled", True)),
        "revision": int(doc.get("revision", 1)),
        "last_test": doc.get("last_test"),
        "model_catalog": doc.get("model_catalog"),
        "created_at": _ensure_utc(doc.get("created_at")),
        "updated_at": _ensure_utc(doc.get("updated_at")),
    }


def llm_binding_to_document(
    *,
    purpose: str,
    connection_id: str | None,
    model: str | None,
    revision: int = 0,
    updated_at: datetime | None = None,
) -> dict[str, Any]:
    now = updated_at or datetime.now(timezone.utc)
    return {
        "_id": str(purpose),
        "purpose": str(purpose),
        "connection_id": str(connection_id) if connection_id else None,
        "model": str(model) if model else None,
        "revision": int(revision),
        "updated_at": _ensure_utc(now),
    }


def llm_binding_from_document(doc: dict[str, Any]) -> dict[str, Any]:
    return {
        "purpose": str(doc.get("purpose") or doc["_id"]),
        "connection_id": doc.get("connection_id"),
        "model": doc.get("model"),
        "revision": int(doc.get("revision", 0)),
        "updated_at": _ensure_utc(doc.get("updated_at")),
    }

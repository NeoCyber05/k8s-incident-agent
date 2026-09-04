"""SQLAlchemy models for the single-workspace integration control plane."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    JSON,
    String,
    Text,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from aiops_its.platform_kernel.database import Base


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class ProviderCatalogEntryModel(Base):
    __tablename__ = "provider_catalog_entries"

    provider_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    version: Mapped[str] = mapped_column(String(64), primary_key=True)
    display_name: Mapped[str] = mapped_column(String(256), nullable=False)
    protocol_version: Mapped[str] = mapped_column(String(64), nullable=False)
    artifact_digest: Mapped[str] = mapped_column(String(256), nullable=False)
    artifact_signature: Mapped[str] = mapped_column(Text, nullable=False)
    dependency_lock: Mapped[dict[str, str]] = mapped_column(JSON, nullable=False)
    capabilities: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    configuration_schema: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    secret_fields: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)


class ProviderInstallationModel(Base):
    __tablename__ = "provider_installations"
    __table_args__ = (
        CheckConstraint(
            "status IN ('PENDING_INSTALL','INSTALLING','INSTALLED','PENDING_UPGRADE',"
            "'UPGRADING','PENDING_ROLLBACK','ROLLING_BACK','PENDING_DISABLE',"
            "'DISABLING','DISABLED','FAILED')",
            name="ck_provider_installation_status",
        ),
    )

    provider_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    installed_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    desired_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    previous_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    last_error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)


class ProviderConnectionModel(Base):
    __tablename__ = "provider_connections"
    __table_args__ = (
        CheckConstraint(
            "status IN ('ACTIVE','DISABLED','UNKNOWN','HEALTHY','UNHEALTHY')",
            name="ck_provider_connection_status",
        ),
    )

    id: Mapped[str] = mapped_column(String(128), primary_key=True)
    provider_id: Mapped[str] = mapped_column(
        String(128),
        ForeignKey("provider_installations.provider_id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    display_name: Mapped[str] = mapped_column(String(256), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="UNKNOWN", index=True)
    parameters: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    encrypted_secrets: Mapped[dict[str, dict[str, Any]]] = mapped_column(
        JSON,
        nullable=False,
        default=dict,
    )
    secret_metadata: Mapped[dict[str, dict[str, Any]]] = mapped_column(
        JSON,
        nullable=False,
        default=dict,
    )
    last_tested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)


class ProviderBindingModel(Base):
    __tablename__ = "provider_bindings"
    __table_args__ = (
        Index(
            "uq_provider_binding_active_capability",
            "capability",
            unique=True,
            postgresql_where=text("active"),
            sqlite_where=text("active = 1"),
        ),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    capability: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    provider_id: Mapped[str] = mapped_column(
        String(128),
        ForeignKey("provider_installations.provider_id", ondelete="RESTRICT"),
        nullable=False,
    )
    connection_id: Mapped[str] = mapped_column(
        String(128),
        ForeignKey("provider_connections.id", ondelete="RESTRICT"),
        nullable=False,
    )
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)


class ProviderOperationModel(Base):
    __tablename__ = "provider_operations"
    __table_args__ = (
        CheckConstraint(
            "operation_type IN ('INSTALL','UPGRADE','ROLLBACK','DISABLE','TEST_CONNECTION')",
            name="ck_provider_operation_type",
        ),
        CheckConstraint(
            "status IN ('QUEUED','RUNNING','SUCCEEDED','FAILED','CANCELLED')",
            name="ck_provider_operation_status",
        ),
        Index(
            "uq_provider_operation_idempotency",
            "operation_type",
            "resource_key",
            "idempotency_key",
            unique=True,
        ),
        Index("ix_provider_operation_claim", "status", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    operation_type: Mapped[str] = mapped_column(String(32), nullable=False)
    resource_key: Mapped[str] = mapped_column(String(256), nullable=False)
    provider_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    connection_id: Mapped[str | None] = mapped_column(
        String(128),
        ForeignKey("provider_connections.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    target_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="QUEUED", index=True)
    request_payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    result_metadata: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ProviderAuditEventModel(Base):
    __tablename__ = "provider_audit_events"
    __table_args__ = (
        Index("ix_provider_audit_resource", "resource_type", "resource_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    actor: Mapped[str] = mapped_column(String(128), nullable=False)
    action: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    resource_type: Mapped[str] = mapped_column(String(64), nullable=False)
    resource_id: Mapped[str] = mapped_column(String(256), nullable=False)
    operation_id: Mapped[str | None] = mapped_column(
        String(64),
        ForeignKey("provider_operations.id", ondelete="SET NULL"),
        nullable=True,
    )
    outcome: Mapped[str] = mapped_column(String(32), nullable=False)
    details: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now, index=True)


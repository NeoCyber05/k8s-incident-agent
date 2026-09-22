"""Add integration marketplace control-plane tables.

Revision ID: 007_integration_control_plane
Revises: 006_lab_runs
Create Date: 2026-09-06
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "007_integration_control_plane"
down_revision: Union[str, None] = "006_lab_runs"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "provider_catalog_entries",
        sa.Column("provider_id", sa.String(length=128), nullable=False),
        sa.Column("version", sa.String(length=64), nullable=False),
        sa.Column("display_name", sa.String(length=256), nullable=False),
        sa.Column("protocol_version", sa.String(length=64), nullable=False),
        sa.Column("artifact_digest", sa.String(length=256), nullable=False),
        sa.Column("artifact_signature", sa.Text(), nullable=False),
        sa.Column("dependency_lock", sa.JSON(), nullable=False),
        sa.Column("capabilities", sa.JSON(), nullable=False),
        sa.Column("configuration_schema", sa.JSON(), nullable=False),
        sa.Column("secret_fields", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("provider_id", "version"),
    )

    op.create_table(
        "provider_installations",
        sa.Column("provider_id", sa.String(length=128), primary_key=True),
        sa.Column("installed_version", sa.String(length=64), nullable=True),
        sa.Column("desired_version", sa.String(length=64), nullable=True),
        sa.Column("previous_version", sa.String(length=64), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("last_error_code", sa.String(length=64), nullable=True),
        sa.Column("last_error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('PENDING_INSTALL','INSTALLING','INSTALLED','PENDING_UPGRADE',"
            "'UPGRADING','PENDING_ROLLBACK','ROLLING_BACK','PENDING_DISABLE',"
            "'DISABLING','DISABLED','FAILED')",
            name="ck_provider_installation_status",
        ),
    )
    op.create_index("ix_provider_installations_status", "provider_installations", ["status"])

    op.create_table(
        "provider_connections",
        sa.Column("id", sa.String(length=128), primary_key=True),
        sa.Column(
            "provider_id",
            sa.String(length=128),
            sa.ForeignKey("provider_installations.provider_id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("display_name", sa.String(length=256), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("parameters", sa.JSON(), nullable=False),
        sa.Column("encrypted_secrets", sa.JSON(), nullable=False),
        sa.Column("secret_metadata", sa.JSON(), nullable=False),
        sa.Column("last_tested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('ACTIVE','DISABLED','UNKNOWN','HEALTHY','UNHEALTHY')",
            name="ck_provider_connection_status",
        ),
    )
    op.create_index("ix_provider_connections_provider_id", "provider_connections", ["provider_id"])
    op.create_index("ix_provider_connections_status", "provider_connections", ["status"])

    op.create_table(
        "provider_operations",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("operation_type", sa.String(length=32), nullable=False),
        sa.Column("resource_key", sa.String(length=256), nullable=False),
        sa.Column("provider_id", sa.String(length=128), nullable=False),
        sa.Column(
            "connection_id",
            sa.String(length=128),
            sa.ForeignKey("provider_connections.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("target_version", sa.String(length=64), nullable=True),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("request_payload", sa.JSON(), nullable=False),
        sa.Column("result_metadata", sa.JSON(), nullable=False),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "operation_type IN ('INSTALL','UPGRADE','ROLLBACK','DISABLE','TEST_CONNECTION')",
            name="ck_provider_operation_type",
        ),
        sa.CheckConstraint(
            "status IN ('QUEUED','RUNNING','SUCCEEDED','FAILED','CANCELLED')",
            name="ck_provider_operation_status",
        ),
    )
    op.create_index("ix_provider_operations_provider_id", "provider_operations", ["provider_id"])
    op.create_index("ix_provider_operations_connection_id", "provider_operations", ["connection_id"])
    op.create_index("ix_provider_operations_status", "provider_operations", ["status"])
    op.create_index(
        "uq_provider_operation_idempotency",
        "provider_operations",
        ["operation_type", "resource_key", "idempotency_key"],
        unique=True,
    )
    op.create_index(
        "ix_provider_operation_claim",
        "provider_operations",
        ["status", "created_at"],
    )

    op.create_table(
        "provider_bindings",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("capability", sa.String(length=128), nullable=False),
        sa.Column(
            "provider_id",
            sa.String(length=128),
            sa.ForeignKey("provider_installations.provider_id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "connection_id",
            sa.String(length=128),
            sa.ForeignKey("provider_connections.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_provider_bindings_capability", "provider_bindings", ["capability"])
    op.create_index(
        "uq_provider_binding_active_capability",
        "provider_bindings",
        ["capability"],
        unique=True,
        postgresql_where=sa.text("active"),
        sqlite_where=sa.text("active = 1"),
    )

    op.create_table(
        "provider_audit_events",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("actor", sa.String(length=128), nullable=False),
        sa.Column("action", sa.String(length=64), nullable=False),
        sa.Column("resource_type", sa.String(length=64), nullable=False),
        sa.Column("resource_id", sa.String(length=256), nullable=False),
        sa.Column(
            "operation_id",
            sa.String(length=64),
            sa.ForeignKey("provider_operations.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("outcome", sa.String(length=32), nullable=False),
        sa.Column("details", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_provider_audit_events_action", "provider_audit_events", ["action"])
    op.create_index("ix_provider_audit_events_created_at", "provider_audit_events", ["created_at"])
    op.create_index(
        "ix_provider_audit_resource",
        "provider_audit_events",
        ["resource_type", "resource_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_table("provider_audit_events")
    op.drop_table("provider_bindings")
    op.drop_table("provider_operations")
    op.drop_table("provider_connections")
    op.drop_table("provider_installations")
    op.drop_table("provider_catalog_entries")


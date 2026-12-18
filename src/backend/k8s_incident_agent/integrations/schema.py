"""MongoDB collection specifications for integrations and providers."""

from __future__ import annotations

from k8s_incident_agent.platform_kernel.mongo_schema import CollectionSpec, IndexSpec

PROVIDER_CATALOG_ENTRIES_COLLECTION = "provider_catalog_entries"
PROVIDER_INSTALLATIONS_COLLECTION = "provider_installations"
PROVIDER_CONNECTIONS_COLLECTION = "provider_connections"
PROVIDER_BINDINGS_COLLECTION = "provider_bindings"
PROVIDER_OPERATIONS_COLLECTION = "provider_operations"
PROVIDER_AUDIT_EVENTS_COLLECTION = "provider_audit_events"


def collection_specs() -> tuple[CollectionSpec, ...]:
    return (
        # 1. provider_catalog_entries
        CollectionSpec(
            name=PROVIDER_CATALOG_ENTRIES_COLLECTION,
            indexes=(
                IndexSpec(
                    keys=(("provider_id", 1), ("version", 1)),
                    name="uq_provider_catalog_provider_ver",
                    unique=True,
                ),
            ),
            validator={
                "$jsonSchema": {
                    "bsonType": "object",
                    "required": [
                        "_id",
                        "provider_id",
                        "version",
                        "display_name",
                        "protocol_version",
                        "artifact_digest",
                        "artifact_signature",
                        "dependency_lock",
                        "capabilities",
                        "configuration_schema",
                        "created_at",
                        "updated_at",
                    ],
                    "properties": {
                        "_id": {"bsonType": "string"},
                        "provider_id": {"bsonType": "string"},
                        "version": {"bsonType": "string"},
                        "display_name": {"bsonType": "string"},
                        "protocol_version": {"bsonType": "string"},
                        "artifact_digest": {"bsonType": "string"},
                        "artifact_signature": {"bsonType": "string"},
                        "dependency_lock": {"bsonType": "object"},
                        "capabilities": {"bsonType": "array"},
                        "configuration_schema": {"bsonType": "object"},
                        "secret_fields": {"bsonType": "array"},
                        "created_at": {"bsonType": "date"},
                        "updated_at": {"bsonType": "date"},
                    },
                }
            },
        ),

        # 2. provider_installations
        CollectionSpec(
            name=PROVIDER_INSTALLATIONS_COLLECTION,
            indexes=(),
            validator={
                "$jsonSchema": {
                    "bsonType": "object",
                    "required": [
                        "_id",
                        "status",
                        "enabled",
                        "created_at",
                        "updated_at",
                    ],
                    "properties": {
                        "_id": {"bsonType": "string"},
                        "installed_version": {"bsonType": ["string", "null"]},
                        "desired_version": {"bsonType": ["string", "null"]},
                        "previous_version": {"bsonType": ["string", "null"]},
                        "status": {"bsonType": "string"},
                        "enabled": {"bsonType": "bool"},
                        "last_error_code": {"bsonType": ["string", "null"]},
                        "last_error_message": {"bsonType": ["string", "null"]},
                        "created_at": {"bsonType": "date"},
                        "updated_at": {"bsonType": "date"},
                    },
                }
            },
        ),

        # 3. provider_connections
        CollectionSpec(
            name=PROVIDER_CONNECTIONS_COLLECTION,
            indexes=(
                IndexSpec(
                    keys=(("provider_id", 1),),
                    name="ix_provider_connections_provider",
                ),
                IndexSpec(
                    keys=(("status", 1),),
                    name="ix_provider_connections_status",
                ),
            ),
            validator={
                "$jsonSchema": {
                    "bsonType": "object",
                    "required": [
                        "_id",
                        "provider_id",
                        "display_name",
                        "enabled",
                        "status",
                        "parameters",
                        "encrypted_secrets",
                        "secret_metadata",
                        "created_at",
                        "updated_at",
                    ],
                    "properties": {
                        "_id": {"bsonType": "string"},
                        "provider_id": {"bsonType": "string"},
                        "display_name": {"bsonType": "string"},
                        "enabled": {"bsonType": "bool"},
                        "status": {"bsonType": "string"},
                        "parameters": {"bsonType": "object"},
                        "encrypted_secrets": {"bsonType": "object"},
                        "secret_metadata": {"bsonType": "object"},
                        "last_tested_at": {"bsonType": ["date", "null"]},
                        "created_at": {"bsonType": "date"},
                        "updated_at": {"bsonType": "date"},
                    },
                }
            },
        ),

        # 4. provider_bindings
        CollectionSpec(
            name=PROVIDER_BINDINGS_COLLECTION,
            indexes=(
                IndexSpec(
                    keys=(("capability", 1),),
                    name="uq_provider_bindings_active_capability",
                    unique=True,
                    options={"partialFilterExpression": {"active": True}},
                ),
            ),
            validator={
                "$jsonSchema": {
                    "bsonType": "object",
                    "required": [
                        "_id",
                        "capability",
                        "provider_id",
                        "connection_id",
                        "active",
                        "created_at",
                        "updated_at",
                    ],
                    "properties": {
                        "_id": {"bsonType": "string"},
                        "capability": {"bsonType": "string"},
                        "provider_id": {"bsonType": "string"},
                        "connection_id": {"bsonType": "string"},
                        "active": {"bsonType": "bool"},
                        "created_at": {"bsonType": "date"},
                        "updated_at": {"bsonType": "date"},
                    },
                }
            },
        ),

        # 5. provider_operations
        CollectionSpec(
            name=PROVIDER_OPERATIONS_COLLECTION,
            indexes=(
                IndexSpec(
                    keys=(("operation_type", 1), ("resource_key", 1), ("idempotency_key", 1)),
                    name="uq_provider_operations_idempotency",
                    unique=True,
                ),
                IndexSpec(
                    keys=(("status", 1), ("created_at", 1)),
                    name="ix_provider_operations_claim",
                ),
            ),
            validator={
                "$jsonSchema": {
                    "bsonType": "object",
                    "required": [
                        "_id",
                        "operation_type",
                        "resource_key",
                        "provider_id",
                        "idempotency_key",
                        "status",
                        "request_payload",
                        "result_metadata",
                        "created_at",
                        "updated_at",
                    ],
                    "properties": {
                        "_id": {"bsonType": "string"},
                        "operation_type": {"bsonType": "string"},
                        "resource_key": {"bsonType": "string"},
                        "provider_id": {"bsonType": "string"},
                        "connection_id": {"bsonType": ["string", "null"]},
                        "target_version": {"bsonType": ["string", "null"]},
                        "idempotency_key": {"bsonType": "string"},
                        "status": {"bsonType": "string"},
                        "request_payload": {"bsonType": "object"},
                        "result_metadata": {"bsonType": "object"},
                        "error_code": {"bsonType": ["string", "null"]},
                        "error_message": {"bsonType": ["string", "null"]},
                        "created_at": {"bsonType": "date"},
                        "updated_at": {"bsonType": "date"},
                        "started_at": {"bsonType": ["date", "null"]},
                        "completed_at": {"bsonType": ["date", "null"]},
                    },
                }
            },
        ),

        # 6. provider_audit_events
        CollectionSpec(
            name=PROVIDER_AUDIT_EVENTS_COLLECTION,
            indexes=(
                IndexSpec(
                    keys=(("resource_type", 1), ("resource_id", 1), ("created_at", 1)),
                    name="ix_provider_audit_resource",
                ),
            ),
            validator={
                "$jsonSchema": {
                    "bsonType": "object",
                    "required": [
                        "_id",
                        "resource_type",
                        "resource_id",
                        "action",
                        "actor",
                        "created_at",
                    ],
                    "properties": {
                        "_id": {"bsonType": "string"},
                        "resource_type": {"bsonType": "string"},
                        "resource_id": {"bsonType": "string"},
                        "action": {"bsonType": "string"},
                        "actor": {"bsonType": "string"},
                        "payload": {"bsonType": "object"},
                        "created_at": {"bsonType": "date"},
                    },
                }
            },
        ),
    )

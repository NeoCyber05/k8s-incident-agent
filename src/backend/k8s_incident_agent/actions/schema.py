"""MongoDB collection specifications for action requests, executions, and audits."""

from __future__ import annotations

from k8s_incident_agent.platform_kernel.mongo_schema import CollectionSpec, IndexSpec

ACTION_REQUESTS_COLLECTION = "action_requests"
ACTION_EXECUTIONS_COLLECTION = "action_executions"
ACTION_AUDIT_EVENTS_COLLECTION = "action_audit_events"


def collection_specs() -> tuple[CollectionSpec, ...]:
    return (
        # 1. action_requests
        CollectionSpec(
            name=ACTION_REQUESTS_COLLECTION,
            indexes=(
                IndexSpec(
                    keys=(("idempotency_key", 1),),
                    name="uq_action_requests_idempotency",
                    unique=True,
                ),
                IndexSpec(
                    keys=(("state", 1), ("claimed_at", 1), ("created_at", 1)),
                    name="ix_action_requests_claim",
                ),
                IndexSpec(
                    keys=(("fingerprint", 1),),
                    name="ix_action_requests_fingerprint",
                ),
                IndexSpec(
                    keys=(("created_at", -1),),
                    name="ix_action_requests_created",
                ),
            ),
            validator={
                "$jsonSchema": {
                    "bsonType": "object",
                    "required": [
                        "_id",
                        "idempotency_key",
                        "action_name",
                        "action_version",
                        "fingerprint",
                        "state",
                        "lock_version",
                        "target_cluster",
                        "target_namespace",
                        "target_resource_kind",
                        "target_resource_name",
                        "source",
                        "created_at",
                        "updated_at",
                        "expires_at",
                    ],
                    "properties": {
                        "_id": {"bsonType": "string"},
                        "idempotency_key": {"bsonType": "string"},
                        "action_name": {"bsonType": "string"},
                        "action_version": {"bsonType": "string"},
                        "fingerprint": {"bsonType": "string"},
                        "state": {"bsonType": "string"},
                        "lock_version": {"bsonType": "int"},
                        "target_cluster": {"bsonType": "string"},
                        "target_namespace": {"bsonType": "string"},
                        "target_resource_kind": {"bsonType": "string"},
                        "target_resource_name": {"bsonType": "string"},
                        "target_resource_uid": {"bsonType": ["string", "null"]},
                        "target_summary": {"bsonType": "string"},
                        "source": {"bsonType": "string"},
                        "source_correlation_ids": {"bsonType": "object"},
                        "arguments": {"bsonType": "object"},
                        "preconditions": {"bsonType": "object"},
                        "transitions": {"bsonType": "array"},
                        "reason": {"bsonType": "string"},
                        "expected_impact": {"bsonType": "string"},
                        "blast_radius": {"bsonType": "string"},
                        "planned_verification": {"bsonType": "string"},
                        "rollback_guidance": {"bsonType": "string"},
                        "risk": {"bsonType": "string"},
                        "failure_code": {"bsonType": ["string", "null"]},
                        "created_at": {"bsonType": "date"},
                        "updated_at": {"bsonType": "date"},
                        "expires_at": {"bsonType": "date"},
                        "claimed_at": {"bsonType": ["date", "null"]},
                        "approval": {"bsonType": ["object", "null"]},
                    },
                }
            },
        ),

        # 2. action_executions
        CollectionSpec(
            name=ACTION_EXECUTIONS_COLLECTION,
            indexes=(
                IndexSpec(
                    keys=(("action_request_id", 1), ("attempt", 1)),
                    name="uq_action_executions_request_attempt",
                    unique=True,
                ),
                IndexSpec(
                    keys=(("worker_id", 1), ("lease_expires_at", 1)),
                    name="ix_action_executions_worker_lease",
                ),
            ),
            validator={
                "$jsonSchema": {
                    "bsonType": "object",
                    "required": [
                        "_id",
                        "action_request_id",
                        "attempt",
                        "executor",
                    ],
                    "properties": {
                        "_id": {"bsonType": "string"},
                        "action_request_id": {"bsonType": "string"},
                        "attempt": {"bsonType": "int"},
                        "claimed_at": {"bsonType": ["date", "null"]},
                        "lease_expires_at": {"bsonType": ["date", "null"]},
                        "worker_id": {"bsonType": ["string", "null"]},
                        "executor": {"bsonType": "string"},
                        "started_at": {"bsonType": ["date", "null"]},
                        "completed_at": {"bsonType": ["date", "null"]},
                        "redacted_output": {"bsonType": ["object", "null"]},
                        "failure_code": {"bsonType": ["string", "null"]},
                        "resource_version_before": {"bsonType": ["string", "null"]},
                        "resource_version_after": {"bsonType": ["string", "null"]},
                        "verification_evidence": {"bsonType": ["array", "null"]},
                    },
                }
            },
        ),

        # 3. action_audit_events
        CollectionSpec(
            name=ACTION_AUDIT_EVENTS_COLLECTION,
            indexes=(
                IndexSpec(
                    keys=(("action_request_id", 1), ("sequence", 1)),
                    name="uq_action_audit_request_seq",
                    unique=True,
                ),
            ),
            validator={
                "$jsonSchema": {
                    "bsonType": "object",
                    "required": [
                        "_id",
                        "action_request_id",
                        "sequence",
                        "event_type",
                        "payload",
                        "created_at",
                    ],
                    "properties": {
                        "_id": {"bsonType": "string"},
                        "action_request_id": {"bsonType": "string"},
                        "sequence": {"bsonType": "int"},
                        "event_type": {"bsonType": "string"},
                        "payload": {"bsonType": "object"},
                        "created_at": {"bsonType": "date"},
                    },
                }
            },
        ),
    )

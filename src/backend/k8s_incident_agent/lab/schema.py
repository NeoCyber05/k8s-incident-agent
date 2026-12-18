"""MongoDB collection specifications for Lab benchmark runs."""

from __future__ import annotations

from k8s_incident_agent.platform_kernel.mongo_schema import CollectionSpec, IndexSpec

LAB_RUNS_COLLECTION = "lab_runs"


def collection_specs() -> tuple[CollectionSpec, ...]:
    return (
        CollectionSpec(
            name=LAB_RUNS_COLLECTION,
            indexes=(
                IndexSpec(
                    keys=(("idempotency_key", 1),),
                    name="uq_lab_runs_idempotency",
                    unique=True,
                    options={"partialFilterExpression": {"idempotency_key": {"$type": "string"}}},
                ),
                IndexSpec(
                    keys=(("scope_key", 1),),
                    name="uq_lab_runs_active_scope",
                    unique=True,
                    options={"partialFilterExpression": {"active": True}},
                ),
                IndexSpec(
                    keys=(("state", 1), ("claimed_at", 1), ("created_at", 1)),
                    name="ix_lab_runs_claim",
                ),
                IndexSpec(
                    keys=(("alert_id", 1),),
                    name="ix_lab_runs_alert_id",
                ),
                IndexSpec(
                    keys=(("created_at", -1),),
                    name="ix_lab_runs_created",
                ),
            ),
            validator={
                "$jsonSchema": {
                    "bsonType": "object",
                    "required": [
                        "_id",
                        "suite_id",
                        "scenario_id",
                        "domain",
                        "runtime_kind",
                        "problem_id",
                        "scope_key",
                        "revision",
                        "telemetry_source",
                        "environment",
                        "execution_mode",
                        "state",
                        "recovery_status",
                        "active",
                    ],
                    "properties": {
                        "_id": {"bsonType": "string"},
                        "suite_id": {"bsonType": "string"},
                        "scenario_id": {"bsonType": "string"},
                        "domain": {"bsonType": "string"},
                        "runtime_kind": {"bsonType": "string"},
                        "target_kind": {"bsonType": ["string", "null"]},
                        "target_id": {"bsonType": ["string", "null"]},
                        "application_id": {"bsonType": ["string", "null"]},
                        "problem_id": {"bsonType": "string"},
                        "namespace": {"bsonType": ["string", "null"]},
                        "affected_node_ids": {"bsonType": "array"},
                        "expected_alert_names": {"bsonType": "array"},
                        "scope_key": {"bsonType": "string"},
                        "idempotency_key": {"bsonType": ["string", "null"]},
                        "revision": {"bsonType": "int"},
                        "hold_for_demo": {"bsonType": "bool"},
                        "demo_hold_seconds": {"bsonType": "int"},
                        "telemetry_source": {"bsonType": "string"},
                        "environment": {"bsonType": "string"},
                        "execution_mode": {"bsonType": "string"},
                        "baseline_timeout_seconds": {"bsonType": "int"},
                        "alert_timeout_seconds": {"bsonType": "int"},
                        "recovery_timeout_seconds": {"bsonType": "int"},
                        "manual_investigation": {"bsonType": "bool"},
                        "manual_hold_seconds": {"bsonType": "int"},
                        "recovery_requested": {"bsonType": "bool"},
                        "state": {"bsonType": "string"},
                        "recovery_status": {"bsonType": "string"},
                        "fault_injected": {"bsonType": "bool"},
                        "mutation_attempted": {"bsonType": "bool"},
                        "pending_terminal_state": {"bsonType": ["string", "null"]},
                        "runtime_run_id": {"bsonType": ["string", "null"]},
                        "runtime_session_id": {"bsonType": ["string", "null"]},
                        "lease_name": {"bsonType": ["string", "null"]},
                        "mutation_receipt_name": {"bsonType": ["string", "null"]},
                        "target_generation": {"bsonType": ["string", "null"]},
                        "alert_id": {"bsonType": ["string", "null"]},
                        "active": {"bsonType": "bool"},
                    },
                }
            },
        ),
    )

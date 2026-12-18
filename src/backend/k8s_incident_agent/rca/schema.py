"""MongoDB collection specifications for RCA runs, evidence, and trace events."""

from __future__ import annotations

from k8s_incident_agent.platform_kernel.mongo_schema import CollectionSpec, IndexSpec

RCA_RUNS_COLLECTION = "rca_runs"
RCA_EVIDENCE_COLLECTION = "rca_evidence"
RCA_TRACE_EVENTS_COLLECTION = "rca_trace_events"


def collection_specs() -> tuple[CollectionSpec, ...]:
    return (
        # 1. rca_runs
        CollectionSpec(
            name=RCA_RUNS_COLLECTION,
            indexes=(
                IndexSpec(
                    keys=(("alert_id", 1), ("analysis_version", 1)),
                    name="uq_rca_runs_alert_version",
                    unique=True,
                ),
                IndexSpec(
                    keys=(("state", 1), ("available_at", 1)),
                    name="ix_rca_runs_due",
                ),
                IndexSpec(
                    keys=(("state", 1), ("lease_expires_at", 1)),
                    name="ix_rca_runs_lease",
                ),
                IndexSpec(
                    keys=(("started_at", -1),),
                    name="ix_rca_runs_started",
                ),
            ),
            validator={
                "$jsonSchema": {
                    "bsonType": "object",
                    "required": [
                        "_id",
                        "alert_id",
                        "analysis_version",
                        "state",
                        "started_at",
                        "available_at",
                        "attempt",
                        "updated_at",
                    ],
                    "properties": {
                        "_id": {"bsonType": "string"},
                        "alert_id": {"bsonType": "string"},
                        "analysis_version": {"bsonType": "int"},
                        "state": {"enum": ["QUEUED", "COLLECTING_CONTEXT", "ANALYZING", "COMPLETED", "FAILED"]},
                        "provider": {"bsonType": ["string", "null"]},
                        "model": {"bsonType": ["string", "null"]},
                        "llm_execution": {"bsonType": ["object", "null"]},
                        "started_at": {"bsonType": "date"},
                        "claimed_at": {"bsonType": ["date", "null"]},
                        "completed_at": {"bsonType": ["date", "null"]},
                        "error_code": {"bsonType": ["string", "null"]},
                        "available_at": {"bsonType": "date"},
                        "lease_expires_at": {"bsonType": ["date", "null"]},
                        "claim_token": {"bsonType": ["string", "null"]},
                        "claimed_by": {"bsonType": ["string", "null"]},
                        "attempt": {"bsonType": "int"},
                        "last_error": {"bsonType": ["string", "null"]},
                        "updated_at": {"bsonType": "date"},
                        "report": {"bsonType": ["object", "null"]},
                    },
                }
            },
        ),

        # 2. rca_evidence
        CollectionSpec(
            name=RCA_EVIDENCE_COLLECTION,
            indexes=(
                IndexSpec(
                    keys=(("run_id", 1),),
                    name="ix_rca_evidence_run_id",
                ),
            ),
            validator={
                "$jsonSchema": {
                    "bsonType": "object",
                    "required": [
                        "_id",
                        "run_id",
                        "type",
                        "query_template_id",
                        "parameters",
                        "time_range",
                        "checksum",
                        "redacted_excerpt",
                        "freshness",
                    ],
                    "properties": {
                        "_id": {"bsonType": "string"},
                        "run_id": {"bsonType": "string"},
                        "type": {"bsonType": "string"},
                        "query_template_id": {"bsonType": "string"},
                        "parameters": {"bsonType": "object"},
                        "time_range": {"bsonType": "object"},
                        "checksum": {"bsonType": "string"},
                        "redacted_excerpt": {"bsonType": "string"},
                        "parsed": {"bsonType": "array"},
                        "metadata": {"bsonType": "object"},
                        "freshness": {"bsonType": "date"},
                    },
                }
            },
        ),

        # 3. rca_trace_events
        CollectionSpec(
            name=RCA_TRACE_EVENTS_COLLECTION,
            indexes=(
                IndexSpec(
                    keys=(("run_id", 1), ("sequence", 1)),
                    name="uq_rca_trace_events_run_seq",
                    unique=True,
                ),
            ),
            validator={
                "$jsonSchema": {
                    "bsonType": "object",
                    "required": [
                        "_id",
                        "run_id",
                        "sequence",
                        "payload",
                        "created_at",
                    ],
                    "properties": {
                        "_id": {"bsonType": "string"},
                        "run_id": {"bsonType": "string"},
                        "sequence": {"bsonType": "int"},
                        "payload": {"bsonType": "object"},
                        "created_at": {"bsonType": "date"},
                    },
                }
            },
        ),
    )

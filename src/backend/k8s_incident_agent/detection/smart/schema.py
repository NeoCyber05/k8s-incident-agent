"""MongoDB collection specifications for smart monitor states and snapshots."""

from __future__ import annotations

from k8s_incident_agent.platform_kernel.mongo_schema import CollectionSpec, IndexSpec

SMART_MONITOR_STATE_COLLECTION = "smart_monitor_state"
SMART_MONITOR_SNAPSHOTS_COLLECTION = "smart_monitor_snapshots"
SNAPSHOT_TTL_SECONDS = 14 * 86400  # 14 days


def collection_specs() -> tuple[CollectionSpec, ...]:
    return (
        # 1. smart_monitor_state
        CollectionSpec(
            name=SMART_MONITOR_STATE_COLLECTION,
            indexes=(
                IndexSpec(
                    keys=(
                        ("source_id", 1),
                        ("segment", 1),
                        ("environment", 1),
                        ("application_id", 1),
                        ("monitor_id", 1),
                        ("entity_id", 1),
                    ),
                    name="uq_smart_monitor_state_identity",
                    unique=True,
                ),
                IndexSpec(
                    keys=(("lease_expires_at", 1),),
                    name="ix_smart_monitor_state_lease",
                ),
                IndexSpec(
                    keys=(("phase", 1), ("mode", 1), ("disposed", 1)),
                    name="ix_smart_monitor_state_exportable",
                ),
            ),
            validator={
                "$jsonSchema": {
                    "bsonType": "object",
                    "required": [
                        "_id",
                        "source_id",
                        "segment",
                        "environment",
                        "application_id",
                        "monitor_id",
                        "entity_id",
                        "labels",
                        "anomalous_streak",
                        "normal_streak",
                        "revision",
                        "disposed",
                        "next_snapshot_sequence",
                        "created_at",
                        "updated_at",
                    ],
                    "properties": {
                        "_id": {"bsonType": "string"},
                        "source_id": {"bsonType": "string"},
                        "segment": {"bsonType": "string"},
                        "environment": {"bsonType": "string"},
                        "application_id": {"bsonType": "string"},
                        "monitor_id": {"bsonType": "string"},
                        "entity_id": {"bsonType": "string"},
                        "metric": {"bsonType": ["string", "null"]},
                        "labels": {"bsonType": "array"},
                        "config_version": {"bsonType": ["string", "null"]},
                        "model_version": {"bsonType": ["string", "null"]},
                        "mode": {"bsonType": ["string", "null"]},
                        "phase": {"bsonType": ["string", "null"]},
                        "anomalous_streak": {"bsonType": "int"},
                        "normal_streak": {"bsonType": "int"},
                        "last_evaluated_at": {"bsonType": ["double", "null"]},
                        "phase_changed_at": {"bsonType": ["double", "null"]},
                        "revision": {"bsonType": "int"},
                        "last_observation_id": {"bsonType": ["string", "null"]},
                        "disposed": {"bsonType": "bool"},
                        "last_result": {"bsonType": ["object", "null"]},
                        "next_due_at": {"bsonType": ["date", "null"]},
                        "claim_token": {"bsonType": ["string", "null"]},
                        "claimed_by": {"bsonType": ["string", "null"]},
                        "lease_expires_at": {"bsonType": ["date", "null"]},
                        "latest_evidence_snapshot_id": {"bsonType": ["string", "null"]},
                        "latest_evidence_evaluated_at": {"bsonType": ["double", "null"]},
                        "next_snapshot_sequence": {"bsonType": "int"},
                        "disposed_at": {"bsonType": ["date", "null"]},
                        "created_at": {"bsonType": "date"},
                        "updated_at": {"bsonType": "date"},
                    },
                }
            },
        ),

        # 2. smart_monitor_snapshots
        CollectionSpec(
            name=SMART_MONITOR_SNAPSHOTS_COLLECTION,
            indexes=(
                IndexSpec(
                    keys=(("state_id", 1), ("sequence", 1)),
                    name="uq_smart_monitor_snapshots_seq",
                    unique=True,
                ),
                IndexSpec(
                    keys=(("state_id", 1), ("evaluated_at", 1)),
                    name="ix_smart_monitor_snapshots_lookup",
                ),
                IndexSpec(
                    keys=(("created_at", 1),),
                    name="ttl_smart_monitor_snapshots",
                    options={"expireAfterSeconds": SNAPSHOT_TTL_SECONDS},
                ),
            ),
            validator={
                "$jsonSchema": {
                    "bsonType": "object",
                    "required": [
                        "_id",
                        "state_id",
                        "sequence",
                        "kind",
                        "phase",
                        "evaluated_at",
                        "result",
                        "created_at",
                    ],
                    "properties": {
                        "_id": {"bsonType": "string"},
                        "state_id": {"bsonType": "string"},
                        "sequence": {"bsonType": "int"},
                        "kind": {"enum": ["transition", "diagnostic"]},
                        "phase": {"bsonType": "string"},
                        "evaluated_at": {"bsonType": "double"},
                        "result": {"bsonType": "object"},
                        "created_at": {"bsonType": "date"},
                    },
                }
            },
        ),
    )

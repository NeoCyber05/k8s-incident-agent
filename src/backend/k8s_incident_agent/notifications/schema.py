"""MongoDB collection specifications for notification attempts and threads."""

from __future__ import annotations

from k8s_incident_agent.platform_kernel.mongo_schema import CollectionSpec, IndexSpec

NOTIFICATION_ATTEMPTS_COLLECTION = "notification_attempts"
NOTIFICATION_THREADS_COLLECTION = "notification_threads"


def collection_specs() -> tuple[CollectionSpec, ...]:
    return (
        # 1. notification_attempts
        CollectionSpec(
            name=NOTIFICATION_ATTEMPTS_COLLECTION,
            indexes=(
                IndexSpec(
                    keys=(("dedup_key", 1),),
                    name="uq_notification_attempts_dedup_key",
                    unique=True,
                ),
                IndexSpec(
                    keys=(("state", 1), ("available_at", 1), ("created_at", 1)),
                    name="ix_notification_attempts_due",
                ),
                IndexSpec(
                    keys=(("state", 1), ("lease_expires_at", 1)),
                    name="ix_notification_attempts_lease",
                ),
                IndexSpec(
                    keys=(("run_id", 1),),
                    name="ix_notification_attempts_run_id",
                ),
                IndexSpec(
                    keys=(("alert_id", 1),),
                    name="ix_notification_attempts_alert_id",
                ),
            ),
            validator={
                "$jsonSchema": {
                    "bsonType": "object",
                    "required": [
                        "_id",
                        "channel",
                        "alert_id",
                        "run_id",
                        "dedup_key",
                        "state",
                        "attempt",
                        "created_at",
                        "updated_at",
                        "phase",
                        "source_revision",
                        "available_at",
                    ],
                    "properties": {
                        "_id": {"bsonType": "string"},
                        "channel": {"bsonType": "string"},
                        "alert_id": {"bsonType": "string"},
                        "run_id": {"bsonType": "string"},
                        "dedup_key": {"bsonType": "string"},
                        "state": {"enum": ["PENDING", "RETRYING", "SENDING", "SENT", "FAILED", "SUPERSEDED"]},
                        "attempt": {"bsonType": "int"},
                        "provider_message_id": {"bsonType": ["string", "null"]},
                        "last_error": {"bsonType": ["string", "null"]},
                        "created_at": {"bsonType": "date"},
                        "updated_at": {"bsonType": "date"},
                        "claimed_at": {"bsonType": ["date", "null"]},
                        "phase": {"bsonType": "string"},
                        "source_revision": {"bsonType": "int"},
                        "available_at": {"bsonType": "date"},
                        "lease_expires_at": {"bsonType": ["date", "null"]},
                        "claim_token": {"bsonType": ["string", "null"]},
                        "claimed_by": {"bsonType": ["string", "null"]},
                    },
                }
            },
        ),

        # 2. notification_threads
        CollectionSpec(
            name=NOTIFICATION_THREADS_COLLECTION,
            indexes=(
                IndexSpec(
                    keys=(("run_id", 1), ("channel", 1)),
                    name="uq_notification_threads_run_channel",
                    unique=True,
                ),
                IndexSpec(
                    keys=(("alert_id", 1),),
                    name="ix_notification_threads_alert_id",
                ),
            ),
            validator={
                "$jsonSchema": {
                    "bsonType": "object",
                    "required": [
                        "_id",
                        "alert_id",
                        "run_id",
                        "channel",
                    ],
                    "properties": {
                        "_id": {"bsonType": "string"},
                        "alert_id": {"bsonType": "string"},
                        "run_id": {"bsonType": "string"},
                        "channel": {"bsonType": "string"},
                        "chat_id": {"bsonType": ["string", "null"]},
                        "provider_message_id": {"bsonType": ["string", "null"]},
                        "current_phase": {"bsonType": ["string", "null"]},
                    },
                }
            },
        ),
    )

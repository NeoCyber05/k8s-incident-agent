"""MongoDB collection specifications for transactional outbox and inbox."""

from __future__ import annotations

from k8s_incident_agent.platform_kernel.mongo_schema import CollectionSpec, IndexSpec

OUTBOX_EVENTS_COLLECTION = "outbox_events"
INBOX_EVENTS_COLLECTION = "inbox_events"
INBOX_TTL_SECONDS = 30 * 86400  # 30 days


def collection_specs() -> tuple[CollectionSpec, ...]:
    return (
        # 1. outbox_events
        CollectionSpec(
            name=OUTBOX_EVENTS_COLLECTION,
            indexes=(
                IndexSpec(
                    keys=(("status", 1), ("created_at", 1)),
                    name="ix_outbox_events_status_created",
                ),
                IndexSpec(
                    keys=(("topic", 1)),
                    name="ix_outbox_events_topic",
                ),
                IndexSpec(
                    keys=(("lease_expires_at", 1)),
                    name="ix_outbox_events_lease",
                ),
                IndexSpec(
                    keys=(("purge_at", 1)),
                    name="ttl_outbox_events_purge",
                    options={"expireAfterSeconds": 0},
                ),
            ),
            validator={
                "$jsonSchema": {
                    "bsonType": "object",
                    "required": [
                        "_id",
                        "topic",
                        "partition_key",
                        "payload",
                        "created_at",
                        "status",
                        "attempts",
                    ],
                    "properties": {
                        "_id": {"bsonType": "string"},
                        "topic": {"bsonType": "string"},
                        "partition_key": {"bsonType": "string"},
                        "payload": {"bsonType": ["object", "string"]},
                        "created_at": {"bsonType": "date"},
                        "published_at": {"bsonType": ["date", "null"]},
                        "status": {"enum": ["pending", "published", "claimed", "failed"]},
                        "attempts": {"bsonType": "int"},
                        "last_error": {"bsonType": ["string", "null"]},
                        "claim_token": {"bsonType": ["string", "null"]},
                        "claimed_by": {"bsonType": ["string", "null"]},
                        "lease_expires_at": {"bsonType": ["date", "null"]},
                        "purge_at": {"bsonType": ["date", "null"]},
                    },
                }
            },
        ),

        # 2. inbox_events
        CollectionSpec(
            name=INBOX_EVENTS_COLLECTION,
            indexes=(
                IndexSpec(
                    keys=(("consumer", 1), ("event_id", 1)),
                    name="uq_inbox_events_consumer_event",
                    unique=True,
                ),
                IndexSpec(
                    keys=(("processed_at", 1)),
                    name="ttl_inbox_events_retention",
                    options={"expireAfterSeconds": INBOX_TTL_SECONDS},
                ),
            ),
            validator={
                "$jsonSchema": {
                    "bsonType": "object",
                    "required": [
                        "_id",
                        "consumer",
                        "event_id",
                        "processed_at",
                    ],
                    "properties": {
                        "_id": {"bsonType": "string"},
                        "consumer": {"bsonType": "string"},
                        "event_id": {"bsonType": "string"},
                        "processed_at": {"bsonType": "date"},
                    },
                }
            },
        ),
    )

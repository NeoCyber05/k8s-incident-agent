"""MongoDB collection specification for operational alerts."""

from __future__ import annotations

from k8s_incident_agent.platform_kernel.mongo_schema import CollectionSpec, IndexSpec

ALERTS_COLLECTION = "alerts"


def collection_specs() -> tuple[CollectionSpec, ...]:
    return (
        CollectionSpec(
            name=ALERTS_COLLECTION,
            indexes=(
                IndexSpec(
                    keys=(("fingerprint", 1),),
                    name="uq_alerts_fingerprint",
                    unique=True,
                ),
                IndexSpec(
                    keys=(("status", 1), ("starts_at", -1)),
                    name="ix_alerts_status_starts",
                ),
                IndexSpec(
                    keys=(("service", 1), ("environment", 1)),
                    name="ix_alerts_service_env",
                ),
                IndexSpec(
                    keys=(("last_seen_at", -1),),
                    name="ix_alerts_last_seen",
                ),
            ),
            validator={
                "$jsonSchema": {
                    "bsonType": "object",
                    "required": [
                        "_id",
                        "fingerprint",
                        "alert_name",
                        "service",
                        "environment",
                        "severity",
                        "status",
                        "starts_at",
                        "received_at",
                        "version",
                        "last_seen_at",
                        "content_hash",
                    ],
                    "properties": {
                        "_id": {"bsonType": "string"},
                        "fingerprint": {"bsonType": "string"},
                        "alert_name": {"bsonType": "string"},
                        "service": {"bsonType": "string"},
                        "environment": {"bsonType": "string"},
                        "severity": {"bsonType": "string"},
                        "status": {"bsonType": "string"},
                        "starts_at": {"bsonType": "date"},
                        "ends_at": {"bsonType": ["date", "null"]},
                        "received_at": {"bsonType": "date"},
                        "version": {"bsonType": "int"},
                        "last_seen_at": {"bsonType": "date"},
                        "content_hash": {"bsonType": "string"},
                        "labels": {"bsonType": "object"},
                        "annotations": {"bsonType": "object"},
                    },
                }
            },
        ),
    )

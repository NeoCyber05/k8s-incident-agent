"""MongoDB collection specifications for incidents and chat sessions."""

from __future__ import annotations

from k8s_incident_agent.platform_kernel.mongo_schema import CollectionSpec, IndexSpec

INCIDENTS_COLLECTION = "incidents"
INCIDENT_ALERTS_COLLECTION = "incident_alerts"
CHAT_SESSIONS_COLLECTION = "chat_sessions"
CHAT_MESSAGES_COLLECTION = "chat_messages"
CHAT_RUNS_COLLECTION = "chat_runs"
CHAT_SESSION_EVENTS_COLLECTION = "chat_session_events"
CHAT_CHANNEL_BINDINGS_COLLECTION = "chat_channel_bindings"


def collection_specs() -> tuple[CollectionSpec, ...]:
    return (
        # 1. incidents
        CollectionSpec(
            name=INCIDENTS_COLLECTION,
            indexes=(
                IndexSpec(
                    keys=(("correlation_key", 1),),
                    name="uq_incidents_active_correlation",
                    unique=True,
                    options={"partialFilterExpression": {"status": {"$in": ["OPEN", "RECOVERY_PENDING"]}}},
                ),
                IndexSpec(
                    keys=(("status", 1), ("close_after", 1)),
                    name="ix_incidents_close_due",
                ),
                IndexSpec(
                    keys=(("lease_expires_at", 1),),
                    name="ix_incidents_lease",
                ),
                IndexSpec(
                    keys=(("last_operational_activity_at", -1),),
                    name="ix_incidents_activity",
                ),
                IndexSpec(
                    keys=(("created_at", -1),),
                    name="ix_incidents_created",
                ),
            ),
            validator={
                "$jsonSchema": {
                    "bsonType": "object",
                    "required": [
                        "_id",
                        "correlation_key",
                        "status",
                        "title",
                        "opened_at",
                        "created_at",
                        "updated_at",
                        "version",
                        "last_operational_activity_at",
                    ],
                    "properties": {
                        "_id": {"bsonType": "string"},
                        "correlation_key": {"bsonType": "string"},
                        "status": {"enum": ["OPEN", "RECOVERY_PENDING", "CLOSED"]},
                        "title": {"bsonType": "string"},
                        "primary_target_id": {"bsonType": ["string", "null"]},
                        "opened_at": {"bsonType": "date"},
                        "recovery_started_at": {"bsonType": ["date", "null"]},
                        "close_after": {"bsonType": ["date", "null"]},
                        "closed_at": {"bsonType": ["date", "null"]},
                        "context_snapshot": {"bsonType": "object"},
                        "created_at": {"bsonType": "date"},
                        "updated_at": {"bsonType": "date"},
                        "version": {"bsonType": "int"},
                        "claim_token": {"bsonType": ["string", "null"]},
                        "claimed_by": {"bsonType": ["string", "null"]},
                        "lease_expires_at": {"bsonType": ["date", "null"]},
                        "last_operational_activity_at": {"bsonType": "date"},
                        "activity_time_estimated": {"bsonType": "bool"},
                    },
                }
            },
        ),

        # 2. incident_alerts
        CollectionSpec(
            name=INCIDENT_ALERTS_COLLECTION,
            indexes=(
                IndexSpec(
                    keys=(("incident_id", 1), ("alert_id", 1)),
                    name="uq_incident_alerts_incident_alert",
                    unique=True,
                ),
                IndexSpec(
                    keys=(("alert_id", 1),),
                    name="ix_incident_alerts_alert_id",
                ),
                IndexSpec(
                    keys=(("fingerprint", 1),),
                    name="ix_incident_alerts_fingerprint",
                ),
            ),
            validator={
                "$jsonSchema": {
                    "bsonType": "object",
                    "required": [
                        "_id",
                        "incident_id",
                        "alert_id",
                        "fingerprint",
                        "alert_version",
                        "correlation_rule",
                        "attached_at",
                        "last_seen_at",
                    ],
                    "properties": {
                        "_id": {"bsonType": "string"},
                        "incident_id": {"bsonType": "string"},
                        "alert_id": {"bsonType": "string"},
                        "fingerprint": {"bsonType": "string"},
                        "alert_version": {"bsonType": "int"},
                        "correlation_rule": {"bsonType": "string"},
                        "attached_at": {"bsonType": "date"},
                        "resolved_at": {"bsonType": ["date", "null"]},
                        "last_seen_at": {"bsonType": "date"},
                    },
                }
            },
        ),

        # 3. chat_sessions
        CollectionSpec(
            name=CHAT_SESSIONS_COLLECTION,
            indexes=(
                IndexSpec(
                    keys=(("kind", 1), ("status", 1), ("incident_assistant_checked_at", 1), ("_id", 1)),
                    name="ix_chat_sessions_incident_assistant_due",
                ),
                IndexSpec(
                    keys=(("incident_id", 1),),
                    name="uq_chat_sessions_incident_id",
                    unique=True,
                    options={"partialFilterExpression": {"incident_id": {"$type": "string"}}},
                ),
                # The planner cannot prove `{incident_id: <value>}` matches the `$type`
                # filter above, so plain lookups need their own (non-partial) index.
                IndexSpec(
                    keys=(("incident_id", 1),),
                    name="ix_chat_sessions_incident_lookup",
                ),
                IndexSpec(
                    keys=(("created_by_actor_id", 1), ("status", 1), ("last_activity_at", -1)),
                    name="ix_chat_sessions_actor_status",
                ),
                IndexSpec(
                    keys=(("status", 1), ("archive_after", 1)),
                    name="ix_chat_sessions_archive_due",
                ),
                IndexSpec(
                    keys=(("title_state", 1), ("title_available_at", 1)),
                    name="ix_chat_sessions_title_due",
                ),
                IndexSpec(
                    keys=(("lease_expires_at", 1),),
                    name="ix_chat_sessions_lease",
                ),
            ),
            validator={
                "$jsonSchema": {
                    "bsonType": "object",
                    "required": [
                        "_id",
                        "kind",
                        "status",
                        "title",
                        "title_state",
                        "title_source",
                        "title_attempt",
                        "scope_type",
                        "created_by_source",
                        "created_by_actor_id",
                        "next_event_sequence",
                        "last_activity_at",
                        "created_at",
                        "updated_at",
                    ],
                    "properties": {
                        "_id": {"bsonType": "string"},
                        "incident_id": {"bsonType": ["string", "null"]},
                        "kind": {"enum": ["INCIDENT", "ADHOC"]},
                        "status": {"enum": ["ACTIVE", "ARCHIVED", "CLOSED"]},
                        "title": {"bsonType": "string"},
                        "title_state": {"enum": ["NOT_REQUIRED", "PENDING", "RETRYING", "READY", "FAILED"]},
                        "title_source": {"enum": ["INCIDENT", "LLM", "FALLBACK"]},
                        "title_attempt": {"bsonType": "int"},
                        "title_available_at": {"bsonType": ["date", "null"]},
                        "scope_type": {"enum": ["SYSTEM", "TARGET", "LAB_SCENARIO"]},
                        "target_id": {"bsonType": ["string", "null"]},
                        "suite_id": {"bsonType": ["string", "null"]},
                        "scenario_id": {"bsonType": ["string", "null"]},
                        "lab_run_id": {"bsonType": ["string", "null"]},
                        "created_by_source": {"enum": ["WEB", "TELEGRAM", "AGENT", "SYSTEM"]},
                        "created_by_actor_id": {"bsonType": "string"},
                        "created_by_display_name": {"bsonType": ["string", "null"]},
                        "has_operator_activity": {"bsonType": "bool"},
                        "next_event_sequence": {"bsonType": "int"},
                        "last_activity_at": {"bsonType": "date"},
                        "archive_after": {"bsonType": ["date", "null"]},
                        "closed_at": {"bsonType": ["date", "null"]},
                        "claim_token": {"bsonType": ["string", "null"]},
                        "claimed_by": {"bsonType": ["string", "null"]},
                        "lease_expires_at": {"bsonType": ["date", "null"]},
                        "created_at": {"bsonType": "date"},
                        "updated_at": {"bsonType": "date"},
                    },
                }
            },
        ),

        # 4. chat_messages
        CollectionSpec(
            name=CHAT_MESSAGES_COLLECTION,
            indexes=(
                IndexSpec(
                    keys=(("session_id", 1), ("created_at", 1)),
                    name="ix_chat_messages_session_created",
                ),
                IndexSpec(
                    keys=(("session_id", 1), ("sequence", 1)),
                    name="ix_chat_messages_session_seq",
                ),
            ),
            validator={
                "$jsonSchema": {
                    "bsonType": "object",
                    "required": [
                        "_id",
                        "session_id",
                        "role",
                        "actor_source",
                        "actor_id",
                        "content",
                        "created_at",
                    ],
                    "properties": {
                        "_id": {"bsonType": "string"},
                        "session_id": {"bsonType": "string"},
                        "run_id": {"bsonType": ["string", "null"]},
                        "role": {"bsonType": "string"},
                        "actor_source": {"bsonType": "string"},
                        "actor_id": {"bsonType": "string"},
                        "actor_display_name": {"bsonType": ["string", "null"]},
                        "content": {"bsonType": "string"},
                        "created_at": {"bsonType": "date"},
                    },
                }
            },
        ),

        # 5. chat_runs
        CollectionSpec(
            name=CHAT_RUNS_COLLECTION,
            indexes=(
                IndexSpec(
                    keys=(("session_id", 1),),
                    name="uq_chat_runs_session_running",
                    unique=True,
                    options={"partialFilterExpression": {"state": "RUNNING"}},
                ),
                IndexSpec(
                    keys=(("session_id", 1), ("state", 1)),
                    name="ix_chat_runs_session_state",
                ),
                IndexSpec(
                    keys=(("lease_expires_at", 1),),
                    name="ix_chat_runs_lease",
                ),
            ),
            validator={
                "$jsonSchema": {
                    "bsonType": "object",
                    "required": [
                        "_id",
                        "session_id",
                        "state",
                        "claim_token",
                        "claimed_by",
                        "lease_expires_at",
                        "started_at",
                        "created_at",
                    ],
                    "properties": {
                        "_id": {"bsonType": "string"},
                        "session_id": {"bsonType": "string"},
                        "state": {"enum": ["RUNNING", "COMPLETED", "FAILED", "CANCELLED"]},
                        "claim_token": {"bsonType": "string"},
                        "claimed_by": {"bsonType": "string"},
                        "lease_expires_at": {"bsonType": "date"},
                        "error_code": {"bsonType": ["string", "null"]},
                        "started_at": {"bsonType": "date"},
                        "completed_at": {"bsonType": ["date", "null"]},
                        "created_at": {"bsonType": "date"},
                    },
                }
            },
        ),

        # 6. chat_session_events
        CollectionSpec(
            name=CHAT_SESSION_EVENTS_COLLECTION,
            indexes=(
                IndexSpec(
                    keys=(("session_id", 1), ("sequence", 1)),
                    name="uq_chat_session_events_session_seq",
                    unique=True,
                ),
            ),
            validator={
                "$jsonSchema": {
                    "bsonType": "object",
                    "required": [
                        "_id",
                        "session_id",
                        "sequence",
                        "event_type",
                        "payload",
                        "actor_source",
                        "actor_id",
                        "created_at",
                    ],
                    "properties": {
                        "_id": {"bsonType": "string"},
                        "session_id": {"bsonType": "string"},
                        "run_id": {"bsonType": ["string", "null"]},
                        "sequence": {"bsonType": "int"},
                        "event_type": {"bsonType": "string"},
                        "payload": {"bsonType": "object"},
                        "actor_source": {"bsonType": "string"},
                        "actor_id": {"bsonType": "string"},
                        "created_at": {"bsonType": "date"},
                    },
                }
            },
        ),

        # 7. chat_channel_bindings
        CollectionSpec(
            name=CHAT_CHANNEL_BINDINGS_COLLECTION,
            indexes=(
                IndexSpec(
                    keys=(("channel", 1), ("external_chat_id", 1), ("external_message_id", 1)),
                    name="uq_chat_channel_bindings_target",
                    unique=True,
                ),
                IndexSpec(
                    keys=(("session_id", 1),),
                    name="ix_chat_channel_bindings_session_id",
                ),
            ),
            validator={
                "$jsonSchema": {
                    "bsonType": "object",
                    "required": [
                        "_id",
                        "session_id",
                        "channel",
                        "external_chat_id",
                        "external_message_id",
                        "binding_kind",
                        "created_at",
                    ],
                    "properties": {
                        "_id": {"bsonType": "string"},
                        "session_id": {"bsonType": "string"},
                        "channel": {"bsonType": "string"},
                        "external_chat_id": {"bsonType": "string"},
                        "external_message_id": {"bsonType": "string"},
                        "binding_kind": {"enum": ["ALERT_NOTIFICATION", "DISCUSSION_PROMPT", "ASSISTANT_REPLY"]},
                        "notification_thread_id": {"bsonType": ["string", "null"]},
                        "created_at": {"bsonType": "date"},
                    },
                }
            },
        ),
    )

"""MongoDB collection specifications for Telegram chat operations."""

from __future__ import annotations

from k8s_incident_agent.platform_kernel.mongo_schema import CollectionSpec, IndexSpec

TELEGRAM_CHAT_UPDATES_COLLECTION = "telegram_chat_updates"
TELEGRAM_CHAT_MESSAGES_COLLECTION = "telegram_chat_messages"
TELEGRAM_TOOL_MESSAGES_COLLECTION = "telegram_tool_messages"
TELEGRAM_CHAT_TARGETS_COLLECTION = "telegram_chat_targets"
TELEGRAM_ACTION_CARDS_COLLECTION = "telegram_action_cards"
TELEGRAM_ACTION_CALLBACKS_COLLECTION = "telegram_action_callbacks"


def collection_specs() -> tuple[CollectionSpec, ...]:
    return (
        # 1. telegram_chat_updates (integer _id)
        CollectionSpec(
            name=TELEGRAM_CHAT_UPDATES_COLLECTION,
            indexes=(
                IndexSpec(
                    keys=(("state", 1), ("available_at", 1), ("_id", 1)),
                    name="ix_telegram_updates_claim",
                ),
                IndexSpec(
                    keys=(("chat_id", 1),),
                    name="ix_telegram_updates_chat_id",
                ),
            ),
            validator={
                "$jsonSchema": {
                    "bsonType": "object",
                    "required": [
                        "_id",
                        "chat_id",
                        "user_id",
                        "state",
                        "attempts",
                        "available_at",
                        "created_at",
                    ],
                    "properties": {
                        "_id": {"bsonType": ["int", "long"]},
                        "message_id": {"bsonType": ["int", "long", "null"]},
                        "chat_id": {"bsonType": ["int", "long"]},
                        "user_id": {"bsonType": ["int", "long"]},
                        "username": {"bsonType": ["string", "null"]},
                        "text": {"bsonType": ["string", "null"]},
                        "state": {"bsonType": "string"},
                        "attempts": {"bsonType": "int"},
                        "available_at": {"bsonType": "date"},
                        "claimed_at": {"bsonType": ["date", "null"]},
                        "completed_at": {"bsonType": ["date", "null"]},
                        "run_id": {"bsonType": ["string", "null"]},
                        "last_error_code": {"bsonType": ["string", "null"]},
                        "reply_to_message_id": {"bsonType": ["int", "long", "null"]},
                        "callback_query_id": {"bsonType": ["string", "null"]},
                        "callback_data": {"bsonType": ["string", "null"]},
                        "session_id": {"bsonType": ["string", "null"]},
                        "created_at": {"bsonType": "date"},
                    },
                }
            },
        ),

        # 2. telegram_chat_messages
        CollectionSpec(
            name=TELEGRAM_CHAT_MESSAGES_COLLECTION,
            indexes=(
                IndexSpec(
                    keys=(("chat_id", 1), ("user_id", 1), ("created_at", 1)),
                    name="ix_telegram_messages_conversation",
                ),
            ),
            validator={
                "$jsonSchema": {
                    "bsonType": "object",
                    "required": [
                        "_id",
                        "chat_id",
                        "user_id",
                        "role",
                        "content",
                        "created_at",
                    ],
                    "properties": {
                        "_id": {"bsonType": "string"},
                        "chat_id": {"bsonType": ["int", "long"]},
                        "user_id": {"bsonType": ["int", "long"]},
                        "role": {"bsonType": "string"},
                        "content": {"bsonType": "string"},
                        "source_update_id": {"bsonType": ["int", "long", "null"]},
                        "run_id": {"bsonType": ["string", "null"]},
                        "session_id": {"bsonType": ["string", "null"]},
                        "created_at": {"bsonType": "date"},
                    },
                }
            },
        ),

        # 3. telegram_tool_messages
        CollectionSpec(
            name=TELEGRAM_TOOL_MESSAGES_COLLECTION,
            indexes=(
                IndexSpec(
                    keys=(("update_id", 1), ("tool_call_id", 1)),
                    name="uq_telegram_tool_messages_call",
                    unique=True,
                ),
            ),
            validator={
                "$jsonSchema": {
                    "bsonType": "object",
                    "required": [
                        "_id",
                        "update_id",
                        "tool_call_id",
                        "telegram_message_id",
                        "created_at",
                    ],
                    "properties": {
                        "_id": {"bsonType": "string"},
                        "update_id": {"bsonType": ["int", "long"]},
                        "tool_call_id": {"bsonType": "string"},
                        "telegram_message_id": {"bsonType": "string"},
                        "created_at": {"bsonType": "date"},
                    },
                }
            },
        ),

        # 4. telegram_chat_targets
        CollectionSpec(
            name=TELEGRAM_CHAT_TARGETS_COLLECTION,
            indexes=(
                IndexSpec(
                    keys=(("chat_id", 1), ("user_id", 1)),
                    name="uq_telegram_chat_targets_chat_user",
                    unique=True,
                ),
            ),
            validator={
                "$jsonSchema": {
                    "bsonType": "object",
                    "required": [
                        "_id",
                        "chat_id",
                        "user_id",
                        "target_id",
                        "updated_at",
                    ],
                    "properties": {
                        "_id": {"bsonType": "string"},
                        "chat_id": {"bsonType": ["int", "long"]},
                        "user_id": {"bsonType": ["int", "long"]},
                        "target_id": {"bsonType": "string"},
                        "adhoc_session_id": {"bsonType": ["string", "null"]},
                        "updated_at": {"bsonType": "date"},
                    },
                }
            },
        ),

        # 5. telegram_action_cards
        CollectionSpec(
            name=TELEGRAM_ACTION_CARDS_COLLECTION,
            indexes=(
                IndexSpec(
                    keys=(("action_request_id", 1), ("chat_id", 1)),
                    name="uq_telegram_action_cards_action_chat",
                    unique=True,
                ),
                IndexSpec(
                    keys=(("delivery_state", 1), ("available_at", 1), ("lease_expires_at", 1)),
                    name="ix_telegram_action_cards_due",
                ),
            ),
            validator={
                "$jsonSchema": {
                    "bsonType": "object",
                    "required": [
                        "_id",
                        "action_request_id",
                        "chat_id",
                        "desired_action_lock_version",
                        "rendered_action_lock_version",
                        "delivery_state",
                        "available_at",
                        "attempt_count",
                        "created_at",
                        "updated_at",
                    ],
                    "properties": {
                        "_id": {"bsonType": "string"},
                        "action_request_id": {"bsonType": "string"},
                        "session_id": {"bsonType": ["string", "null"]},
                        "chat_id": {"bsonType": ["int", "long"]},
                        "message_id": {"bsonType": ["int", "long", "null"]},
                        "reply_to_message_id": {"bsonType": ["int", "long", "null"]},
                        "desired_action_lock_version": {"bsonType": "int"},
                        "rendered_action_lock_version": {"bsonType": "int"},
                        "rendered_state": {"bsonType": ["string", "null"]},
                        "delivery_state": {"bsonType": "string"},
                        "available_at": {"bsonType": "date"},
                        "claimed_at": {"bsonType": ["date", "null"]},
                        "lease_expires_at": {"bsonType": ["date", "null"]},
                        "claim_token": {"bsonType": ["string", "null"]},
                        "claimed_by": {"bsonType": ["string", "null"]},
                        "attempt_count": {"bsonType": "int"},
                        "last_error_code": {"bsonType": ["string", "null"]},
                        "last_error_message": {"bsonType": ["string", "null"]},
                        "created_at": {"bsonType": "date"},
                        "updated_at": {"bsonType": "date"},
                    },
                }
            },
        ),

        # 6. telegram_action_callbacks
        CollectionSpec(
            name=TELEGRAM_ACTION_CALLBACKS_COLLECTION,
            indexes=(
                IndexSpec(
                    keys=(("card_id", 1),),
                    name="ix_telegram_action_callbacks_card_id",
                ),
                IndexSpec(
                    keys=(("expires_at", 1),),
                    name="ix_telegram_action_callbacks_expires_at",
                ),
            ),
            validator={
                "$jsonSchema": {
                    "bsonType": "object",
                    "required": [
                        "_id",
                        "card_id",
                        "intent",
                        "expires_at",
                        "action_fingerprint_snapshot",
                        "created_at",
                    ],
                    "properties": {
                        "_id": {"bsonType": "string"},
                        "card_id": {"bsonType": "string"},
                        "intent": {"bsonType": "string"},
                        "bound_user_id": {"bsonType": ["int", "long", "null"]},
                        "reason_code": {"bsonType": ["string", "null"]},
                        "prompt_message_id": {"bsonType": ["int", "long", "null"]},
                        "expires_at": {"bsonType": "date"},
                        "consumed_at": {"bsonType": ["date", "null"]},
                        "action_fingerprint_snapshot": {"bsonType": "string"},
                        "card_message_id_snapshot": {"bsonType": ["int", "long", "null"]},
                        "created_at": {"bsonType": "date"},
                    },
                }
            },
        ),
    )

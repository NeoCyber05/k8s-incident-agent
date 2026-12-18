"""MongoDB collection specifications for LLM settings, connections, and bindings."""

from __future__ import annotations

from k8s_incident_agent.platform_kernel.mongo_schema import CollectionSpec, IndexSpec

LLM_SETTINGS_COLLECTION = "llm_settings"
LLM_CONNECTIONS_COLLECTION = "llm_connections"
LLM_BINDINGS_COLLECTION = "llm_bindings"


def collection_specs() -> tuple[CollectionSpec, ...]:
    return (
        # 1. llm_settings
        CollectionSpec(
            name=LLM_SETTINGS_COLLECTION,
            indexes=(),
            validator={
                "$jsonSchema": {
                    "bsonType": "object",
                    "required": [
                        "_id",
                        "revision",
                        "provider",
                        "model",
                        "timeout_seconds",
                        "updated_at",
                    ],
                    "properties": {
                        "_id": {"bsonType": ["int", "long", "string"]},
                        "revision": {"bsonType": ["int", "long"]},
                        "provider": {"bsonType": "string"},
                        "base_url": {"bsonType": ["string", "null"]},
                        "model": {"bsonType": "string"},
                        "timeout_seconds": {"bsonType": ["double", "int"]},
                        "encrypted_api_key": {"bsonType": ["object", "null"]},
                        "api_key_hint": {"bsonType": ["string", "null"]},
                        "updated_at": {"bsonType": "date"},
                    },
                }
            },
        ),

        # 2. llm_connections
        CollectionSpec(
            name=LLM_CONNECTIONS_COLLECTION,
            indexes=(
                IndexSpec(
                    keys=(("name", 1),),
                    name="uq_llm_connections_name",
                    unique=True,
                ),
            ),
            validator={
                "$jsonSchema": {
                    "bsonType": "object",
                    "required": [
                        "_id",
                        "name",
                        "provider",
                        "model",
                        "timeout_seconds",
                        "enabled",
                        "revision",
                        "created_at",
                        "updated_at",
                    ],
                    "properties": {
                        "_id": {"bsonType": "string"},
                        "name": {"bsonType": "string"},
                        "provider": {"enum": ["openai_compatible", "gemini", "openrouter", "litellm"]},
                        "base_url": {"bsonType": ["string", "null"]},
                        "model": {"bsonType": "string"},
                        "timeout_seconds": {"bsonType": ["double", "int"]},
                        "encrypted_api_key": {"bsonType": ["object", "null"]},
                        "api_key_hint": {"bsonType": ["string", "null"]},
                        "enabled": {"bsonType": "bool"},
                        "revision": {"bsonType": ["int", "long"]},
                        "last_test": {"bsonType": ["object", "null"]},
                        "model_catalog": {"bsonType": ["object", "null"]},
                        "created_at": {"bsonType": "date"},
                        "updated_at": {"bsonType": "date"},
                    },
                }
            },
        ),

        # 3. llm_bindings
        CollectionSpec(
            name=LLM_BINDINGS_COLLECTION,
            indexes=(
                IndexSpec(
                    keys=(("purpose", 1),),
                    name="uq_llm_bindings_purpose",
                    unique=True,
                ),
            ),
            validator={
                "$jsonSchema": {
                    "bsonType": "object",
                    "required": [
                        "_id",
                        "revision",
                        "updated_at",
                    ],
                    "properties": {
                        "_id": {"enum": ["default", "assistant", "rca", "agent"]},
                        "connection_id": {"bsonType": ["string", "null"]},
                        "model": {"bsonType": ["string", "null"]},
                        "revision": {"bsonType": ["int", "long"]},
                        "updated_at": {"bsonType": "date"},
                    },
                }
            },
        ),
    )

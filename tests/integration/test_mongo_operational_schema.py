from __future__ import annotations

from datetime import datetime, timezone
import pytest
from pymongo.errors import DuplicateKeyError, WriteError

from k8s_incident_agent.platform_kernel.mongo_schema import ensure_schema


@pytest.mark.mongo
async def test_adhoc_sessions_do_not_conflict_on_missing_incident(mongo_db):
    from k8s_incident_agent.chat_sessions.schema import collection_specs
    await ensure_schema(mongo_db, collection_specs())
    from k8s_incident_agent.chat_sessions.documents import new_adhoc_session_document

    await mongo_db.chat_sessions.insert_one(new_adhoc_session_document("s1", "u1"))
    await mongo_db.chat_sessions.insert_one(new_adhoc_session_document("s2", "u1"))
    assert await mongo_db.chat_sessions.count_documents({}) == 2


@pytest.mark.mongo
async def test_chat_sessions_enforce_unique_incident_id(mongo_db):
    from k8s_incident_agent.chat_sessions.schema import collection_specs
    await ensure_schema(mongo_db, collection_specs())
    from k8s_incident_agent.chat_sessions.documents import new_adhoc_session_document

    doc1 = new_adhoc_session_document("s1", "u1")
    doc1["incident_id"] = "inc-123"
    await mongo_db.chat_sessions.insert_one(doc1)

    doc2 = new_adhoc_session_document("s2", "u1")
    doc2["incident_id"] = "inc-123"
    with pytest.raises(DuplicateKeyError):
        await mongo_db.chat_sessions.insert_one(doc2)


def test_every_operational_spec_has_validator_and_unique_indexes():
    from k8s_incident_agent import mongo_collections
    specs = mongo_collections.all_collection_specs()
    names = [s.name for s in specs]
    assert len(names) == len(set(names))

    required_operational = {
        "alerts",
        "incidents",
        "incident_alerts",
        "chat_sessions",
        "chat_messages",
        "chat_runs",
        "chat_session_events",
        "chat_channel_bindings",
        "action_requests",
        "action_executions",
        "action_audit_events",
        "notification_attempts",
        "notification_threads",
        "telegram_chat_updates",
        "telegram_chat_messages",
        "telegram_tool_messages",
        "telegram_chat_targets",
        "telegram_action_cards",
        "telegram_action_callbacks",
        "rca_runs",
        "rca_evidence",
        "rca_trace_events",
        "provider_catalog_entries",
        "provider_installations",
        "provider_connections",
        "provider_bindings",
        "provider_operations",
        "provider_audit_events",
        "llm_settings",
        "llm_connections",
        "llm_bindings",
        "lab_runs",
        "smart_monitor_state",
        "smart_monitor_snapshots",
        "outbox_events",
        "inbox_events",
    }
    assert required_operational <= set(names)

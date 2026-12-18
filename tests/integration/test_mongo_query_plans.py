"""Integration tests verifying explain plan avoids COLLSCAN on all 7 hot operational query patterns."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
import pytest

from k8s_incident_agent.mongo_collections import all_collection_specs, bootstrap


def _extract_field_names(keys: tuple) -> list[str]:
    if not keys:
        return []
    if isinstance(keys[0], tuple):
        return [k[0] for k in keys]
    return [keys[0]]


def test_mongo_collection_specs_cover_hot_queries():
    """Static assertion: verify that every hot query pattern has a declared index in CollectionSpecs."""
    specs_by_name = {spec.name: spec for spec in all_collection_specs()}

    # 1. Webhook alert lookup: alerts.find({"fingerprint": ...})
    alerts_spec = specs_by_name["alerts"]
    alert_fields = [_extract_field_names(idx.keys) for idx in alerts_spec.indexes]
    assert any("fingerprint" in fields for fields in alert_fields), "Missing fingerprint index on alerts"

    # 2. Incident membership: chat_sessions.find({"incident_id": ...})
    cs_spec = specs_by_name["chat_sessions"]
    cs_fields = [_extract_field_names(idx.keys) for idx in cs_spec.indexes]
    assert any("incident_id" in fields for fields in cs_fields), "Missing incident_id index on chat_sessions"

    # 3. RCA analysis version: rca_runs.find({"alert_id": ...}).sort("analysis_version", -1)
    rca_spec = specs_by_name["rca_runs"]
    rca_fields = [_extract_field_names(idx.keys) for idx in rca_spec.indexes]
    assert any(
        len(f) >= 2 and f[0] == "alert_id" and f[1] == "analysis_version"
        for f in rca_fields
    ), "Missing alert_id + analysis_version compound index on rca_runs"

    # 4. Work queues due+reclaim:
    # 4a. rca_runs due
    assert any(
        len(f) >= 2 and f[0] == "state" and f[1] == "available_at"
        for f in rca_fields
    ), "Missing state + available_at index on rca_runs"

    # 4b. notification_attempts due
    notif_spec = specs_by_name["notification_attempts"]
    notif_fields = [_extract_field_names(idx.keys) for idx in notif_spec.indexes]
    assert any(
        len(f) >= 2 and f[0] == "state" and f[1] == "available_at"
        for f in notif_fields
    ), "Missing state + available_at index on notification_attempts"

    # 4c. telegram_chat_updates claim
    tg_spec = specs_by_name["telegram_chat_updates"]
    tg_fields = [_extract_field_names(idx.keys) for idx in tg_spec.indexes]
    assert any(
        len(f) >= 2 and f[0] == "state" and f[1] == "available_at"
        for f in tg_fields
    ), "Missing state + available_at index on telegram_chat_updates"

    # 5. Chat history replay: chat_messages.find({"session_id": ...}).sort("sequence", 1) or created_at
    cm_spec = specs_by_name["chat_messages"]
    cm_fields = [_extract_field_names(idx.keys) for idx in cm_spec.indexes]
    assert any(
        len(f) >= 2 and f[0] == "session_id" and f[1] in ("sequence", "created_at")
        for f in cm_fields
    ), "Missing session_id compound index on chat_messages"

    # 6. Provider bindings: llm_bindings.find({"purpose": ...})
    llm_spec = specs_by_name["llm_bindings"]
    llm_fields = [_extract_field_names(idx.keys) for idx in llm_spec.indexes]
    assert any("purpose" in fields for fields in llm_fields), "Missing purpose index on llm_bindings"

    # 7. Lab active scopes / runs: lab_runs.find({"state": ...}) / scope_key
    lab_spec = specs_by_name["lab_runs"]
    lab_fields = [_extract_field_names(idx.keys) for idx in lab_spec.indexes]
    assert any("state" in fields for fields in lab_fields), "Missing state index on lab_runs"
    assert any("scope_key" in fields for fields in lab_fields), "Missing scope_key index on lab_runs"


@pytest.mark.asyncio
async def test_mongo_query_plans_have_no_collscan(mongo_db, assert_uses_index):
    """Verify on live MongoDB that all 7 hot query patterns use IXSCAN and never COLLSCAN."""
    # Ensure all collections and indexes are initialized
    await bootstrap(mongo_db)

    # 1. Webhook alert lookup: alerts.find({"fingerprint": ...})
    await assert_uses_index(
        mongo_db.alerts,
        filter={"fingerprint": "alert-fp-test-001"},
    )

    # 2. Incident membership: chat_sessions.find({"incident_id": ...})
    await assert_uses_index(
        mongo_db.chat_sessions,
        filter={"incident_id": "incident-test-002"},
    )

    # 3. RCA analysis version: rca_runs.find({"alert_id": ...}).sort("analysis_version", -1)
    await assert_uses_index(
        mongo_db.rca_runs,
        filter={"alert_id": "alert-test-003"},
        sort=[("analysis_version", -1)],
    )

    # 4. Work queues due+reclaim:
    # 4a. rca_runs due check
    await assert_uses_index(
        mongo_db.rca_runs,
        filter={"state": "QUEUED", "available_at": {"$lte": datetime.now(timezone.utc)}},
    )
    # 4b. notification_attempts due check
    await assert_uses_index(
        mongo_db.notification_attempts,
        filter={"state": "PENDING", "available_at": {"$lte": datetime.now(timezone.utc)}},
    )
    # 4c. telegram_chat_updates claim check
    await assert_uses_index(
        mongo_db.telegram_chat_updates,
        filter={"state": "QUEUED", "available_at": {"$lte": datetime.now(timezone.utc)}},
    )

    # 5. Chat history replay: chat_messages.find({"session_id": ...}).sort("sequence", 1) or created_at
    await assert_uses_index(
        mongo_db.chat_messages,
        filter={"session_id": "session-test-005"},
        sort=[("sequence", 1)],
    )
    await assert_uses_index(
        mongo_db.chat_messages,
        filter={"session_id": "session-test-005"},
        sort=[("created_at", 1)],
    )

    # 6. Provider bindings: llm_bindings.find({"purpose": ...})
    await assert_uses_index(
        mongo_db.llm_bindings,
        filter={"purpose": "default"},
    )

    # 7. Lab active scopes / runs: lab_runs.find({"state": ...})
    await assert_uses_index(
        mongo_db.lab_runs,
        filter={"state": "RUNNING"},
    )
    await assert_uses_index(
        mongo_db.lab_runs,
        filter={"scope_key": "scope-test-007", "active": True},
    )

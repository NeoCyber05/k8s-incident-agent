from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from aiops_its.agent.tools import ToolRegistry
from aiops_its.agent.tools.base import AgentTool, ToolResult
from aiops_its.agent.tools.its.base import ItsNodeArgs
from aiops_its.agent.tools.its.proposals import ProposeItsPoeResetTool, ProposeItsWorkOrderTool
from aiops_its.chat_sessions.documents import chat_session_to_document
from aiops_its.chat_sessions.domain import ChatSession
from aiops_its.chat_sessions.incident_assistant import IncidentAssistantPublisher

NOW = datetime(2026, 10, 17, tzinfo=timezone.utc)


async def seed_incident(db, *, state="COMPLETED", labels=None, missing=None):
    sid, iid, aid, rid = (str(uuid4()) for _ in range(4))
    session = ChatSession.for_incident(iid, "Mất điện tủ CB-01", NOW, id=sid)
    await db.chat_sessions.insert_one(chat_session_to_document(session))
    await db.incidents.insert_one({"_id": iid, "title": session.title, "status": "OPEN", "opened_at": NOW})
    await db.alerts.insert_one({"_id": aid, "status": "FIRING", "labels": labels or {"domain": "its", "cabinet_id": "CB-01"}})
    await db.incident_alerts.insert_one({"_id": f"{iid}:{aid}", "incident_id": iid, "alert_id": aid, "resolved_at": None, "attached_at": NOW})
    await db.rca_runs.insert_one({
        "_id": rid, "alert_id": aid, "analysis_version": 1, "state": state, "started_at": NOW,
        "report": {"summary": "Nguồn điện lưới CB-01 bị mất.", "root_causes": [{"title": "Mất nguồn", "explanation": "UPS đã cạn", "evidence_ids": ["metric-power"]}],
                   "missing_data": missing or [], "suggested_actions": [{"action": "Kiểm tra nguồn điện"}]},
    })
    await db.rca_evidence.insert_one({"_id": str(uuid4()), "run_id": rid, "type": "METRIC", "redacted_excerpt": "its_cabinet_power_supply_ok=0"})
    await db.action_requests.create_index("idempotency_key", unique=True)
    return SimpleNamespace(session_id=sid, incident_id=iid, alert_id=aid, run_id=rid)


class LocateFailure(AgentTool):
    name = "locate_its_upstream_failure"
    args_schema = ItsNodeArgs

    def __init__(self):
        self.calls = 0
        self.error = False

    async def execute(self, **kwargs):
        self.calls += 1
        if self.error:
            return ToolResult(status="error", summary="Telemetry unavailable", error="FieldStateUnavailable")
        return ToolResult(status="success", summary="CB-01 mất điện, 3 thiết bị bị ảnh hưởng.", data={
            "recommended_action": {"tool": "its_create_field_work_order", "node_id": "CB-01", "category": "power", "priority": "P1"},
        })


def publisher(db):
    locate = LocateFailure()
    def registry_factory(*, action_service):
        return ToolRegistry([locate, ProposeItsWorkOrderTool(action_service)])
    return IncidentAssistantPublisher(db, tool_registry_factory=registry_factory, now_fn=lambda: NOW), locate


async def test_publishes_report_and_typed_hitl_without_user_prompt(mongo_db):
    case = await seed_incident(mongo_db)
    assistant, locate = publisher(mongo_db)
    assert await assistant.process_once() == 2
    assert await assistant.process_once() == 0
    messages = await mongo_db.chat_messages.find({}).to_list(length=10)
    assert len(messages) == 2
    assert all(m["role"] == "ASSISTANT" and m["actor_source"] == "AGENT" for m in messages)
    report = next(m for m in messages if m["run_id"] == case.run_id)
    assert "Nguồn điện lưới" in report["content"]
    assert "its_cabinet_power_supply_ok=0" in report["content"]
    assert "UPS đã cạn" in report["content"]
    assert "metric-power" in report["content"]
    action = await mongo_db.action_requests.find_one({})
    assert await mongo_db.action_requests.count_documents({}) == 1
    assert action["state"] == "awaiting_approval"
    assert action["action_name"] == "its_create_field_work_order"
    assert action["source"] == "rca_report"
    assert action["source_correlation_ids"] == {
        "session_id": case.session_id, "incident_id": case.incident_id,
        "alert_id": case.alert_id, "rca_run_id": case.run_id,
    }
    assert locate.calls == 1
    assert await mongo_db.chat_runs.count_documents({}) == 0
    assert await mongo_db.action_executions.count_documents({}) == 0


async def test_retry_after_action_persisted_does_not_duplicate(mongo_db, monkeypatch):
    case = await seed_incident(mongo_db)
    assistant, _ = publisher(mongo_db)
    original = assistant._propose
    async def crash_after_propose(*args):
        await original(*args)
        raise RuntimeError("worker restarted after persisting proposal")
    monkeypatch.setattr(assistant, "_propose", crash_after_propose)
    await assistant.process_once()
    monkeypatch.setattr(assistant, "_propose", original)
    await assistant.process_once()
    assert await mongo_db.action_requests.count_documents({}) == 1
    assert await mongo_db.chat_messages.count_documents({}) == 2
    assert await mongo_db.chat_session_events.count_documents({"event_type": "action_proposed"}) == 1
    assert (await mongo_db.chat_sessions.find_one({"_id": case.session_id}))["incident_assistant_action_run_id"] == case.run_id


@pytest.mark.parametrize("state", ["FAILED", "INSUFFICIENT_DATA"])
async def test_failed_or_incomplete_investigation_publishes_missing_evidence_without_proposal(mongo_db, state):
    case = await seed_incident(mongo_db, state=state)
    assistant, locate = publisher(mongo_db)
    assert await assistant.process_once() == 2
    message = await mongo_db.chat_messages.find_one({"run_id": case.run_id})
    assert "Bằng chứng còn thiếu" in message["content"]
    assert locate.calls == 0
    assert await mongo_db.action_requests.count_documents({}) == 0


@pytest.mark.parametrize("change", ["closed_session", "closed_incident", "resolved", "symptom"])
async def test_closed_recovered_or_symptom_incident_does_not_propose(mongo_db, change):
    case = await seed_incident(mongo_db)
    if change == "closed_session":
        await mongo_db.chat_sessions.update_one({"_id": case.session_id}, {"$set": {"status": "CLOSED"}})
    elif change == "closed_incident":
        await mongo_db.incidents.update_one({"_id": case.incident_id}, {"$set": {"status": "CLOSED"}})
    elif change == "resolved":
        await mongo_db.alerts.update_one({"_id": case.alert_id}, {"$set": {"status": "RESOLVED"}})
        await mongo_db.incidents.update_one({"_id": case.incident_id}, {"$set": {"status": "RECOVERY_PENDING"}})
    else:
        await mongo_db.incidents.update_one({"_id": case.incident_id}, {"$set": {"context_snapshot": {"its": {"roles": {case.alert_id: {"role": "symptom"}}}}}})
    assistant, locate = publisher(mongo_db)
    await assistant.process_once()
    assert locate.calls == 0
    assert await mongo_db.action_requests.count_documents({}) == 0
    if change.startswith("closed"):
        assert await mongo_db.chat_messages.count_documents({}) == 0


async def test_live_evidence_failure_is_retried_without_duplicate_report(mongo_db):
    await seed_incident(mongo_db)
    assistant, locate = publisher(mongo_db)
    locate.error = True
    await assistant.process_once()
    assert await mongo_db.action_requests.count_documents({}) == 0
    locate.error = False
    await assistant.process_once()
    assert locate.calls == 2
    assert await mongo_db.chat_messages.count_documents({}) == 2
    assert await mongo_db.action_requests.count_documents({}) == 1


async def test_scan_is_bounded_and_reaches_sessions_after_first_batch(mongo_db):
    for _ in range(12):
        await seed_incident(mongo_db, state="FAILED")
    assistant, _ = publisher(mongo_db)
    assert await assistant.process_once(limit=10) == 20
    assert await assistant.process_once(limit=10) == 4
    assert await mongo_db.chat_messages.count_documents({}) == 24


async def test_newer_in_progress_rca_does_not_propose_using_stale_report(mongo_db):
    case = await seed_incident(mongo_db)
    await mongo_db.rca_runs.insert_one({"_id": str(uuid4()), "alert_id": case.alert_id, "analysis_version": 2, "state": "ANALYZING", "started_at": NOW + timedelta(seconds=10)})
    assistant, locate = publisher(mongo_db)
    assert await assistant.process_once() == 1
    assert locate.calls == 0
    assert await mongo_db.action_requests.count_documents({}) == 0


async def test_cloud_free_text_and_missing_target_are_advisory_only(mongo_db):
    await seed_incident(mongo_db, labels={"namespace": "social-network"})
    await mongo_db.rca_runs.update_one({}, {"$set": {"report.suggested_actions": [
        {"action": "kubectl delete service"},
        {"tool": {"name": "restart_workload", "arguments": {}}},
    ]}})
    assistant, locate = publisher(mongo_db)
    assert await assistant.process_once() == 2
    assert locate.calls == 0
    assert await mongo_db.action_requests.count_documents({}) == 0


async def test_previous_alert_occurrence_rca_is_not_replayed(mongo_db):
    await seed_incident(mongo_db)
    await mongo_db.rca_runs.update_one({}, {"$set": {"started_at": NOW - timedelta(minutes=20)}})
    assistant, locate = publisher(mongo_db)
    assert await assistant.process_once() == 1
    assert locate.calls == 0
    assert await mongo_db.action_requests.count_documents({}) == 0


async def test_failed_rca_without_report_still_posts_failure(mongo_db):
    case = await seed_incident(mongo_db, state="FAILED")
    await mongo_db.rca_runs.update_one({}, {"$set": {"report": None, "error_code": "METRICS_UNAVAILABLE"}})
    assistant, locate = publisher(mongo_db)
    assert await assistant.process_once() == 2
    message = await mongo_db.chat_messages.find_one({"run_id": case.run_id})
    assert "METRICS_UNAVAILABLE" in message["content"]
    assert "Bằng chứng còn thiếu" in message["content"]
    assert locate.calls == 0


async def test_cloud_only_proposes_registered_valid_arguments_with_explicit_target(mongo_db):
    await seed_incident(mongo_db, labels={"namespace": "payments"})
    target = {"cluster": "primary", "namespace": "payments", "resource_kind": "Deployment", "resource_name": "checkout"}
    await mongo_db.rca_runs.update_one({}, {"$set": {"report.suggested_actions": [
        {"tool": {"name": "unsupported_shell", "target": target}},
        {"tool": {"name": "scale_workload", "arguments": {"replicas": -99}, "target": target}},
        {"executable_action": {"name": "restart_workload", "arguments": {}, "target": target}, "reason": "Restart unhealthy checkout"},
    ]}})
    assistant, locate = publisher(mongo_db)
    assert await assistant.process_once() == 2
    assert await mongo_db.action_requests.count_documents({}) == 1
    action = await mongo_db.action_requests.find_one({})
    assert action["action_name"] == "restart_workload"
    assert {key: action[f"target_{key}"] for key in target} == target
    assert await mongo_db.action_executions.count_documents({}) == 0
    assert locate.calls == 0


async def test_recovery_during_evidence_collection_prevents_new_proposal(mongo_db, monkeypatch):
    case = await seed_incident(mongo_db)
    assistant, locate = publisher(mongo_db)
    original = locate.execute
    async def observe_recovery(**kwargs):
        await mongo_db.alerts.update_one({"_id": case.alert_id}, {"$set": {"status": "RESOLVED"}})
        return await original(**kwargs)
    monkeypatch.setattr(locate, "execute", observe_recovery)
    assert await assistant.process_once() == 2
    assert await mongo_db.action_requests.count_documents({}) == 0


async def test_isolated_device_recommendation_creates_typed_poe_proposal(mongo_db):
    await seed_incident(mongo_db, labels={"domain": "its", "device_id": "CAM-02"})
    locate = LocateFailure()
    locate.execute = AsyncMock(return_value=ToolResult(status="success", summary="CAM-02 offline while upstream is healthy", data={
        "recommended_action": {"tool": "its_reset_poe_port", "device_id": "CAM-02", "switch_id": "SW-01", "switch_port": "2"},
    }))
    def registry_factory(*, action_service):
        proposal = ProposeItsPoeResetTool(action_service)
        proposal._assess = AsyncMock(return_value=("device_offline", None))
        return ToolRegistry([locate, proposal])
    assistant = IncidentAssistantPublisher(mongo_db, tool_registry_factory=registry_factory)
    assert await assistant.process_once() == 2
    action = await mongo_db.action_requests.find_one({})
    assert action["action_name"] == "its_reset_poe_port"
    assert action["arguments"] == {"device_id": "CAM-02"}
    assert action["state"] == "awaiting_approval"
    assert await mongo_db.action_executions.count_documents({}) == 0


async def test_cloud_tool_suggestion_maps_target_from_alert_labels(mongo_db):
    await seed_incident(mongo_db, labels={"namespace": "payments", "service": "checkout"})
    await mongo_db.rca_runs.update_one({}, {"$set": {"report.suggested_actions": [
        {"action": "Khởi động lại checkout", "risk": "MEDIUM",
         "tool": {"name": "restart_workload", "target": {"resource_kind": "Deployment", "resource_name": "checkout"}, "arguments": {}}},
    ]}})
    assistant, _ = publisher(mongo_db)
    await assistant.process_once()
    action = await mongo_db.action_requests.find_one({})
    assert action["action_name"] == "restart_workload"
    assert (action["target_cluster"], action["target_namespace"], action["target_resource_name"]) == ("primary", "payments", "checkout")


async def test_missing_data_still_proposes_but_skips_high_risk(mongo_db):
    await seed_incident(mongo_db, labels={"namespace": "payments", "service": "checkout"}, missing=["Thiếu log"])
    await mongo_db.rca_runs.update_one({}, {"$set": {"report.suggested_actions": [
        {"tool": {"name": "patch_service_target_port", "target": {"resource_kind": "Service", "resource_name": "checkout"}, "arguments": {"port": 8080}}},
        {"tool": {"name": "restart_workload", "target": {"resource_kind": "Deployment", "resource_name": "checkout"}}},
    ]}})
    assistant, _ = publisher(mongo_db)
    await assistant.process_once()
    names = [doc["action_name"] async for doc in mongo_db.action_requests.find({})]
    assert names == ["restart_workload"]

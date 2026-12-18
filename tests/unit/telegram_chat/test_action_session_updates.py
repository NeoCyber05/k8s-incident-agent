from datetime import datetime, timezone

from k8s_incident_agent.actions.domain import ActionProposalSource, ActionRequest, ActionRisk, ActionState, TargetRef
from k8s_incident_agent.actions.repository import ActionRepository
from k8s_incident_agent.platform_kernel.config import settings
from k8s_incident_agent.telegram_chat.action_integration import TelegramActionTransitionRecorder, reconcile_pending_action_cards


async def test_transition_updates_web_once_and_late_bindings_get_cards(mongo_db, monkeypatch):
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(settings, "TELEGRAM_ALLOWED_CHAT_IDS", "2001,2002")
    await mongo_db.chat_sessions.insert_one({"_id": "incident-session", "status": "ACTIVE", "next_event_sequence": 1})
    request = ActionRequest.create(
        action_name="scale_workload", action_version="1", arguments={"replicas": 3},
        target=TargetRef(cluster="primary", namespace="payments", resource_kind="Deployment", resource_name="api"),
        target_summary="payments/api", source=ActionProposalSource.RCA_REPORT,
        source_correlation_ids={"session_id": "incident-session"}, reason="High latency",
        expected_impact="More capacity", risk=ActionRisk.MEDIUM, blast_radius="API",
        planned_verification="Check replicas", rollback_guidance="Scale down", idempotency_key="proposal", now=now,
    )
    request.state = ActionState.AWAITING_APPROVAL
    recorder = TelegramActionTransitionRecorder(allowed_chat_ids=frozenset({2001, 2002}))
    await ActionRepository(mongo_db, transition_recorder=recorder).create(request)
    await recorder.record(mongo_db, request)
    assert await mongo_db.chat_session_events.count_documents({}) == 1
    assert await mongo_db.telegram_action_cards.count_documents({}) == 0
    for chat_id in (2001, 2002):
        await mongo_db.chat_channel_bindings.insert_one({
            "session_id": "incident-session", "channel": "TELEGRAM", "external_chat_id": str(chat_id),
            "external_message_id": "99", "binding_kind": "ALERT_NOTIFICATION",
        })
        assert await reconcile_pending_action_cards(mongo_db) == 1
    assert await reconcile_pending_action_cards(mongo_db) == 0
    assert await mongo_db.telegram_action_cards.count_documents({}) == 2
    request.state = ActionState.REJECTED
    request.lock_version += 1
    await recorder.record(mongo_db, request)
    events = await mongo_db.chat_session_events.find({}).sort("sequence", 1).to_list(length=5)
    assert [event["payload"]["state"] for event in events] == ["awaiting_approval", "rejected"]
    assert all(event["payload"]["action_id"] == request.id for event in events)

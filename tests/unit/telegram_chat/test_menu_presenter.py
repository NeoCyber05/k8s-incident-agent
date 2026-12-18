"""Contract tests for pure Telegram menu presenter."""

from __future__ import annotations

from datetime import datetime, timezone
import pytest

from k8s_incident_agent.actions.domain import (
    ActionProposalSource,
    ActionRequest,
    ActionRisk,
    ActionState,
    TargetRef,
)
from k8s_incident_agent.chat_sessions.domain import (
    ActorSource,
    ChatSession,
    ScopeType,
    SessionKind,
    SessionScope,
    SessionStatus,
    TitleSource,
)
from k8s_incident_agent.targets.models import OperationalTargetSummary
from k8s_incident_agent.telegram_chat.commands import target_callback_token
from k8s_incident_agent.telegram_chat.menu_presenter import (
    TelegramView,
    render_command_center,
    render_incident_list,
    render_pending_actions,
    render_target_list,
)

UTC_NOW = datetime(2026, 9, 22, 8, 30, 0, tzinfo=timezone.utc)


def _sample_target(target_id: str = "cluster-a/production/hotel-res") -> OperationalTargetSummary:
    return OperationalTargetSummary(
        target_id=target_id,
        application_id="hotel-reservation",
        namespace="hotel-res",
        observed_state="DEGRADED",
        observed_at=UTC_NOW,
    )


def _sample_session(session_id: str = "sess-1001", title: str = "Sự cố mất kết nối cơ sở dữ liệu") -> ChatSession:
    return ChatSession(
        id=session_id,
        kind=SessionKind.INCIDENT,
        status=SessionStatus.ACTIVE,
        incident_id="inc-1001",
        title=title,
        title_source=TitleSource.INCIDENT,
        scope=SessionScope(type=ScopeType.SYSTEM),
        created_by_source=ActorSource.SYSTEM,
        created_by_actor_id="system",
        created_at=UTC_NOW,
        updated_at=UTC_NOW,
        last_activity_at=UTC_NOW,
    )


def _sample_action(action_id: str = "act-1001", state: ActionState = ActionState.AWAITING_APPROVAL) -> ActionRequest:
    target = TargetRef(
        cluster="primary",
        namespace="hotel-res",
        resource_kind="Deployment",
        resource_name="frontend",
    )
    request = ActionRequest.create(
        action_name="restart_workload",
        action_version="1",
        arguments={"workload_kind": "Deployment"},
        target=target,
        target_summary="hotel-res/frontend",
        source=ActionProposalSource.ASSISTANT_CONVERSATION,
        source_correlation_ids={"chat_id": "2001"},
        reason="Khởi động lại pod frontend để giảm memory leak",
        expected_impact="Gián đoạn tạm thời khoảng 5 giây",
        risk=ActionRisk.MEDIUM,
        blast_radius="Chỉ ảnh hưởng pod frontend",
        planned_verification="rollout_status",
        rollback_guidance="Không cần rollback",
        idempotency_key="idemp-1001",
        now=UTC_NOW,
        request_id=action_id,
    )
    if state != ActionState.PROPOSED:
        request.state = state
    return request


def test_telegram_view_is_frozen():
    view = TelegramView(text="Xin chào", reply_markup={"inline_keyboard": []})
    with pytest.raises(Exception):
        view.text = "Thay đổi"


def test_command_center_with_selected_target():
    target = _sample_target()
    view = render_command_center(current_target=target, incident_count=2, pending_count=3)

    assert "K8s Incident Agent" in view.text
    assert "Trung tâm vận hành" in view.text
    assert target.target_id in view.text
    assert target.observed_state in view.text
    assert "Sự cố đang mở: 2" in view.text or "2 sự cố" in view.text or "2" in view.text
    assert "Hành động chờ duyệt: 3" in view.text or "3 hành động" in view.text or "3" in view.text

    assert view.reply_markup == {
        "inline_keyboard": [
            [
                {"text": "🚨 Sự cố · 2", "callback_data": "menu:incidents"},
                {"text": "⏳ Chờ duyệt · 3", "callback_data": "menu:pending"},
            ],
            [
                {"text": "🎯 Mục tiêu", "callback_data": "menu:targets"},
                {"text": "🆕 Phiên mới", "callback_data": "menu:new"},
            ],
        ]
    }


def test_command_center_without_target():
    view = render_command_center(current_target=None, incident_count=0, pending_count=0)

    assert "K8s Incident Agent" in view.text
    assert "Chưa chọn mục tiêu" in view.text
    assert view.reply_markup == {
        "inline_keyboard": [
            [
                {"text": "🚨 Sự cố · 0", "callback_data": "menu:incidents"},
                {"text": "⏳ Chờ duyệt · 0", "callback_data": "menu:pending"},
            ],
            [
                {"text": "🎯 Mục tiêu", "callback_data": "menu:targets"},
                {"text": "🆕 Phiên mới", "callback_data": "menu:new"},
            ],
        ]
    }


def test_target_list_rendering():
    targets = [
        _sample_target("cluster-a/hotel-res"),
        _sample_target("cluster-b/payment-service"),
    ]
    view = render_target_list(targets)

    assert "Mục tiêu vận hành" in view.text
    assert view.reply_markup is not None
    keyboard = view.reply_markup["inline_keyboard"]
    assert len(keyboard) >= 2

    # Check bounded 16-hex callback tokens
    expected_token_0 = target_callback_token("cluster-a/hotel-res")
    expected_token_1 = target_callback_token("cluster-b/payment-service")

    assert keyboard[0][0]["callback_data"] == f"nav:target:{expected_token_0}"
    assert keyboard[1][0]["callback_data"] == f"nav:target:{expected_token_1}"
    assert "cluster-a/hotel-res" in keyboard[0][0]["text"]
    assert "cluster-b/payment-service" in keyboard[1][0]["text"]


def test_target_list_empty():
    view = render_target_list([])
    assert "Không có mục tiêu" in view.text


def test_incident_list_rendering():
    sessions = [
        _sample_session("sess-1", "Sự cố dịch vụ thanh toán"),
        _sample_session("sess-2", "Nghẽn hàng đợi thông báo"),
    ]
    view = render_incident_list(sessions)

    assert "Sự cố đang mở" in view.text
    assert view.reply_markup is not None
    keyboard = view.reply_markup["inline_keyboard"]
    assert len(keyboard) >= 2

    assert keyboard[0][0]["callback_data"] == "nav:incident:sess-1"
    assert "Sự cố dịch vụ thanh toán" in keyboard[0][0]["text"]
    assert keyboard[1][0]["callback_data"] == "nav:incident:sess-2"
    assert "Nghẽn hàng đợi thông báo" in keyboard[1][0]["text"]


def test_incident_list_empty():
    view = render_incident_list([])
    assert "Không có sự cố" in view.text


def test_pending_actions_rendering():
    actions = [
        _sample_action("act-1"),
        _sample_action("act-2"),
    ]
    view = render_pending_actions(actions, now=UTC_NOW)

    assert "Hành động chờ duyệt" in view.text
    assert view.reply_markup is not None
    keyboard = view.reply_markup["inline_keyboard"]
    assert len(keyboard) >= 2

    assert keyboard[0][0]["callback_data"] == "nav:action:act-1"
    assert keyboard[1][0]["callback_data"] == "nav:action:act-2"
    assert "hotel-res/frontend" in view.text


def test_pending_actions_empty():
    view = render_pending_actions([], now=UTC_NOW)
    assert "Không có hành động nào chờ duyệt" in view.text

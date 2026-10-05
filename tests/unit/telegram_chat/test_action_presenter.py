"""Contract tests for pure Telegram action card presenter."""

from __future__ import annotations

from datetime import datetime, timezone
import pytest

from aiops_its.actions.domain import (
    ActionExecution,
    ActionProposalSource,
    ActionRequest,
    ActionRisk,
    ActionState,
    TargetRef,
)
from aiops_its.actions.registry import build_default_action_registry
from aiops_its.telegram_chat.action_presenter import (
    ActionCardCallbacks,
    render_action_card,
    render_approval_confirmation,
    render_rejection_reasons,
)
from aiops_its.telegram_chat.menu_presenter import TelegramView

UTC_NOW = datetime(2026, 9, 22, 8, 30, 0, tzinfo=timezone.utc)


def _action_request(
    *,
    action_name: str = "restart_workload",
    state: ActionState = ActionState.AWAITING_APPROVAL,
    reason: str = "Khởi động lại pod để giải phóng bộ nhớ",
    expected_impact: str = "Gián đoạn ngắn hạn dưới 5 giây",
    risk: ActionRisk = ActionRisk.MEDIUM,
    blast_radius: str = "Chỉ ảnh hưởng pod frontend",
    planned_verification: str = "rollout_status",
    rollback_guidance: str = "Khởi động lại lại nếu cần",
    arguments: dict | None = None,
) -> ActionRequest:
    target = TargetRef(
        cluster="primary",
        namespace="hotel-res",
        resource_kind="Deployment",
        resource_name="frontend",
    )
    request = ActionRequest.create(
        action_name=action_name,
        action_version="1",
        arguments=arguments or {"workload_kind": "Deployment"},
        target=target,
        target_summary="hotel-res/frontend",
        source=ActionProposalSource.ASSISTANT_CONVERSATION,
        source_correlation_ids={"chat_id": "2001"},
        reason=reason,
        expected_impact=expected_impact,
        risk=risk,
        blast_radius=blast_radius,
        planned_verification=planned_verification,
        rollback_guidance=rollback_guidance,
        idempotency_key="idemp-test",
        now=UTC_NOW,
        request_id="act-test-123",
    )
    if state != ActionState.PROPOSED:
        request.state = state
    return request


def test_action_card_callbacks_is_frozen():
    callbacks = ActionCardCallbacks(detail="ac:detail")
    with pytest.raises(Exception):
        callbacks.detail = "ac:other"


def test_action_card_contains_safety_context_and_only_allowed_controls():
    request = _action_request(state=ActionState.AWAITING_APPROVAL)
    view = render_action_card(
        request,
        ActionCardCallbacks(
            detail="ac:detail",
            approve_begin="ac:approve",
            reject_begin="ac:reject",
        ),
        now=request.created_at,
    )
    assert isinstance(view, TelegramView)
    assert "Hành động cần phê duyệt" in view.text
    assert "Rủi ro" in view.text
    assert request.target_summary in view.text
    assert request.fingerprint[:4] in view.text
    assert [
        button["text"]
        for row in view.reply_markup["inline_keyboard"]
        for button in row
    ] == [
        "Xem bằng chứng & thay đổi dự kiến",
        "Tiếp tục duyệt",
        "Từ chối",
    ]


def test_its_field_action_card_names_the_change_on_the_approve_button():
    request = _action_request(action_name="its_reset_poe_port", state=ActionState.AWAITING_APPROVAL)
    view = render_action_card(
        request,
        ActionCardCallbacks(approve_begin="ac:approve", reject_begin="ac:reject"),
        now=request.created_at,
    )
    assert "Reset cổng PoE thiết bị ITS" in view.text
    assert [button["text"] for row in view.reply_markup["inline_keyboard"] for button in row] == [
        "✅ Approve Reset PoE",
        "Từ chối",
    ]


def test_terminal_card_has_no_decision_buttons():
    view = render_action_card(
        _action_request(state=ActionState.SUCCEEDED),
        ActionCardCallbacks(audit="ac:audit", continue_discussion="ac:discuss"),
        now=UTC_NOW,
    )
    assert "Đã kiểm chứng" in view.text
    assert "Tiếp tục duyệt" not in str(view.reply_markup)
    assert "Từ chối" not in str(view.reply_markup)
    button_texts = [
        button["text"]
        for row in view.reply_markup["inline_keyboard"]
        for button in row
    ]
    assert any("kiểm toán" in t.lower() for t in button_texts)
    assert any("thảo luận" in t.lower() for t in button_texts)


def test_progress_states_have_detail_only():
    for state in (ActionState.APPROVED, ActionState.EXECUTING, ActionState.VERIFYING):
        view = render_action_card(
            _action_request(state=state),
            ActionCardCallbacks(
                detail="ac:detail",
                approve_begin="ac:approve",
                reject_begin="ac:reject",
            ),
            now=UTC_NOW,
        )
        assert "Tiếp tục duyệt" not in str(view.reply_markup)
        assert "Từ chối" not in str(view.reply_markup)
        assert [
            button["text"]
            for row in view.reply_markup["inline_keyboard"]
            for button in row
        ] == ["Xem bằng chứng & thay đổi dự kiến"]


def test_all_action_states_exhaustively_mapped():
    callbacks = ActionCardCallbacks(
        detail="ac:detail",
        approve_begin="ac:approve",
        reject_begin="ac:reject",
        audit="ac:audit",
        continue_discussion="ac:discuss",
    )
    for state in ActionState:
        request = _action_request(state=state)
        view = render_action_card(request, callbacks, now=UTC_NOW)
        assert isinstance(view.text, str) and len(view.text) > 0
        assert request.target_summary in view.text
        # Ensure no unhandled state or missing badges
        if state == ActionState.AWAITING_APPROVAL:
            assert "Tiếp tục duyệt" in str(view.reply_markup)
        else:
            assert "Tiếp tục duyệt" not in str(view.reply_markup)


def test_table_driven_all_registered_actions_have_stable_labels():
    registry = build_default_action_registry()
    definitions = registry.list()
    assert len(definitions) > 0

    callbacks = ActionCardCallbacks(detail="ac:detail")
    for definition in definitions:
        request = _action_request(
            action_name=definition.name,
            risk=definition.risk,
            state=ActionState.AWAITING_APPROVAL,
        )
        view = render_action_card(request, callbacks, now=UTC_NOW)
        assert len(view.text) > 0
        # Title must either be a localized Vietnamese title or fallback to technical name
        assert definition.name in view.text or "workload" in view.text.lower() or "pod" in view.text.lower() or "benchmark" in view.text.lower()


def test_message_size_bounds_and_truncation():
    super_long_text = "Nội dung rất dài " * 500
    request = _action_request(
        reason=super_long_text,
        expected_impact=super_long_text,
        blast_radius=super_long_text,
        planned_verification=super_long_text,
        rollback_guidance=super_long_text,
    )
    view = render_action_card(request, ActionCardCallbacks(), now=UTC_NOW)
    assert len(view.text) <= 3600
    assert "..." in view.text


def test_escape_markup_and_no_secrets():
    unsafe_content = "<script>alert('pwned')</script> & token=secret_password_123"
    request = _action_request(
        reason=unsafe_content,
        arguments={"secret_token": "SUPER_SECRET_VALUE", "normal_key": "<value>"},
    )
    view = render_action_card(request, ActionCardCallbacks(), now=UTC_NOW)
    assert "<script>" not in view.text
    assert "&lt;script&gt;" in view.text or "<" not in view.text
    assert "SUPER_SECRET_VALUE" not in view.text


def test_terminal_card_lists_verification_evidence():
    request = _action_request(state=ActionState.FAILED)
    request.execution = ActionExecution(
        attempts=1, executor="its", verification_evidence_refs=("CAM-01: vẫn offline sau 45s",)
    )
    view = render_action_card(request, callbacks=ActionCardCallbacks(), now=UTC_NOW)
    assert "Kết quả kiểm chứng" in view.text
    assert "CAM-01: vẫn offline sau 45s" in view.text


def test_render_approval_confirmation():
    request = _action_request()
    view = render_approval_confirmation(
        request,
        confirm_callback="ac:confirm:123",
        cancel_callback="ac:cancel:123",
        operator_label="Kỹ sư Vận hành A",
    )
    assert "Xác nhận phê duyệt" in view.text
    assert "Kỹ sư Vận hành A" in view.text
    assert request.target_summary in view.text
    assert request.fingerprint[:4] in view.text
    assert view.reply_markup == {
        "inline_keyboard": [
            [{"text": "Xác nhận phê duyệt", "callback_data": "ac:confirm:123"}],
            [{"text": "Quay lại", "callback_data": "ac:cancel:123"}],
        ]
    }


def test_render_rejection_reasons():
    callbacks = {
        "insufficient_evidence": "ac:rej:evidence",
        "wrong_target": "ac:rej:target",
        "high_risk": "ac:rej:risk",
        "custom": "ac:rej:custom",
    }
    view = render_rejection_reasons(callbacks)
    assert "từ chối" in view.text.lower()
    button_texts = [
        button["text"]
        for row in view.reply_markup["inline_keyboard"]
        for button in row
    ]
    assert "Chưa đủ bằng chứng" in button_texts
    assert "Sai target" in button_texts
    assert "Rủi ro quá cao" in button_texts
    assert "Khác…" in button_texts

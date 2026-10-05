"""Pure Telegram action-card presenters for Guided Command Center and ACP approvals."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import html
import re
from typing import Any, Mapping

from aiops_its.actions.domain import ActionRequest, ActionRisk, ActionState
from aiops_its.telegram_chat.menu_presenter import TelegramView

MAX_CARD_TEXT_LENGTH = 3600

ACTION_LOCALIZED_TITLES: dict[str, str] = {
    "restart_workload": "Khởi động lại workload",
    "scale_workload": "Điều chỉnh số lượng replica",
    "rollout_undo": "Hoàn tác triển khai (Rollout Undo)",
    "patch_workload_image": "Cập nhật image container",
    "patch_service_target_port": "Cập nhật target port của service",
    "patch_config_value": "Cập nhật giá trị cấu hình",
    "delete_failed_pod": "Xóa pod bị lỗi",
    "start_lab_run": "Bắt đầu bài kiểm tra benchmark",
    "recover_lab_run": "Khôi phục bài kiểm tra benchmark",
    "cancel_lab_run": "Hủy bài kiểm tra benchmark",
    "execute_lab_shell": "Thực thi lệnh shell benchmark",
    "submit_benchmark_detection": "Nộp kết quả phát hiện sự cố",
    "submit_benchmark_localization": "Nộp kết quả định vị nguyên nhân",
    "submit_benchmark_analysis": "Nộp kết quả phân tích sự cố",
    "submit_benchmark_mitigation": "Nộp kết quả khắc phục sự cố",
    "its_reset_poe_port": "Reset cổng PoE thiết bị ITS",
    "its_reboot_device": "Khởi động lại thiết bị ITS",
    "its_create_field_work_order": "Tạo phiếu sửa chữa",
}

# Field actions name the change on the button itself so a phone operator knows
# what they approve; the second confirmation step still applies.
APPROVE_BUTTON_LABELS: dict[str, str] = {
    "its_reset_poe_port": "✅ Approve Reset PoE",
    "its_reboot_device": "✅ Approve Reboot",
    "its_create_field_work_order": "✅ Approve Work Order",
}
DEFAULT_APPROVE_BUTTON_LABEL = "Tiếp tục duyệt"

RISK_BADGES: dict[ActionRisk, str] = {
    ActionRisk.LOW: "THẤP",
    ActionRisk.MEDIUM: "TRUNG BÌNH",
    ActionRisk.HIGH: "CAO",
}

STATE_HEADERS: dict[ActionState, str] = {
    ActionState.PROPOSED: "📋 Đề xuất hành động mới",
    ActionState.AWAITING_APPROVAL: "⚡ Hành động cần phê duyệt",
    ActionState.APPROVED: "⏳ Đã phê duyệt · chờ thực thi",
    ActionState.EXECUTING: "🔄 Đang thực thi",
    ActionState.VERIFYING: "🔍 Đang kiểm chứng",
    ActionState.SUCCEEDED: "✅ Hoàn tất · Đã kiểm chứng",
    ActionState.FAILED: "❌ Thực thi thất bại",
    ActionState.INCONCLUSIVE: "⚠️ Chưa thể xác nhận kết quả",
    ActionState.REJECTED: "🚫 Đã từ chối",
    ActionState.EXPIRED: "⏰ Đã hết hạn",
    ActionState.CANCELLED: "🛑 Đã hủy",
    ActionState.POLICY_DENIED: "⛔ Bị policy từ chối",
}

REJECTION_REASON_LABELS: dict[str, str] = {
    "insufficient_evidence": "Chưa đủ bằng chứng",
    "wrong_target": "Sai target",
    "high_risk": "Rủi ro quá cao",
    "custom": "Khác…",
}

_SECRET_KEY_PATTERN = re.compile(r"(secret|token|password|credential|auth|key)", re.IGNORECASE)


@dataclass(frozen=True)
class ActionCardCallbacks:
    detail: str | None = None
    approve_begin: str | None = None
    reject_begin: str | None = None
    audit: str | None = None
    continue_discussion: str | None = None


def _format_remaining_time(expires_at: datetime, now: datetime) -> str:
    now_utc = now if now.tzinfo is not None else now.replace(tzinfo=timezone.utc)
    exp_utc = expires_at if expires_at.tzinfo is not None else expires_at.replace(tzinfo=timezone.utc)
    diff = int((exp_utc - now_utc).total_seconds())
    if diff <= 0:
        return "Đã hết hạn"
    minutes, seconds = divmod(diff, 60)
    if minutes > 0:
        return f"còn {minutes}m {seconds}s"
    return f"còn {seconds}s"


def _sanitize_and_escape(value: str | None) -> str:
    if not value:
        return ""
    # Mask obvious credential assignments
    sanitized = re.sub(
        r"(?i)(password|secret|token|key|credential)\s*[:=]\s*['\"]?[^\s'\"]+['\"]?",
        r"\1=[redacted]",
        value,
    )
    return html.escape(sanitized)


def _safe_truncate(text: str, max_length: int = MAX_CARD_TEXT_LENGTH) -> str:
    if len(text) <= max_length:
        return text
    truncate_suffix = "\n\n<i>... [nội dung đã được rút gọn để đảm bảo giới hạn hiển thị]</i>"
    allowed_length = max(0, max_length - len(truncate_suffix))
    return text[:allowed_length] + truncate_suffix


def render_action_card(
    request: ActionRequest,
    callbacks: ActionCardCallbacks,
    now: datetime,
) -> TelegramView:
    """Render an immutable, stateful action card for an ActionRequest."""
    header = STATE_HEADERS.get(request.state, "⚡ Hành động")
    localized_title = ACTION_LOCALIZED_TITLES.get(request.action_name, request.action_name)
    risk_label = RISK_BADGES.get(request.risk, request.risk.value.upper())
    short_fp = request.fingerprint[:8]

    lines = [
        f"<b>{header}</b>\n",
        f"🛠️ Hành động: <b>{html.escape(localized_title)}</b> (<code>{html.escape(request.action_name)}</code>)",
        f"🎯 Mục tiêu: <b>{html.escape(request.target_summary)}</b>",
        f"🛡️ Rủi ro: <b>{risk_label}</b>",
    ]

    if request.state == ActionState.AWAITING_APPROVAL:
        remaining = _format_remaining_time(request.expires_at, now)
        lines.append(f"⏳ Thời hạn duyệt: <b>{remaining}</b>")

    if request.reason:
        lines.append(f"\n📝 <b>Lý do:</b> {_sanitize_and_escape(request.reason)}")

    if request.expected_impact:
        lines.append(f"💥 <b>Tác động dự kiến:</b> {_sanitize_and_escape(request.expected_impact)}")

    if request.blast_radius:
        lines.append(f"🌐 <b>Phạm vi ảnh hưởng:</b> {_sanitize_and_escape(request.blast_radius)}")

    if request.planned_verification:
        lines.append(f"🔍 <b>Kiểm chứng dự kiến:</b> {_sanitize_and_escape(request.planned_verification)}")

    if request.rollback_guidance:
        lines.append(f"🔄 <b>Rollback:</b> {_sanitize_and_escape(request.rollback_guidance)}")

    evidence = request.execution.verification_evidence_refs if request.execution else ()
    if evidence and request.state in (ActionState.SUCCEEDED, ActionState.FAILED, ActionState.INCONCLUSIVE):
        lines.append("\n🔬 <b>Kết quả kiểm chứng:</b>")
        lines.extend(f"  • {_sanitize_and_escape(item)}" for item in evidence[:5])

    lines.append(f"\n🔑 Mã xác thực (Fingerprint): <code>{short_fp}</code>")

    raw_text = "\n".join(lines)
    text = _safe_truncate(raw_text, MAX_CARD_TEXT_LENGTH)

    # Build reply markup according to ActionState
    inline_keyboard: list[list[dict[str, str]]] = []

    if request.state == ActionState.AWAITING_APPROVAL:
        if callbacks.detail:
            inline_keyboard.append([
                {"text": "Xem bằng chứng & thay đổi dự kiến", "callback_data": callbacks.detail}
            ])
        decision_row: list[dict[str, str]] = []
        if callbacks.approve_begin:
            label = APPROVE_BUTTON_LABELS.get(request.action_name, DEFAULT_APPROVE_BUTTON_LABEL)
            decision_row.append({"text": label, "callback_data": callbacks.approve_begin})
        if callbacks.reject_begin:
            decision_row.append({"text": "Từ chối", "callback_data": callbacks.reject_begin})
        if decision_row:
            inline_keyboard.append(decision_row)

    elif request.state in (ActionState.APPROVED, ActionState.EXECUTING, ActionState.VERIFYING):
        if callbacks.detail:
            inline_keyboard.append([
                {"text": "Xem bằng chứng & thay đổi dự kiến", "callback_data": callbacks.detail}
            ])

    elif request.state in (
        ActionState.SUCCEEDED,
        ActionState.FAILED,
        ActionState.INCONCLUSIVE,
        ActionState.REJECTED,
        ActionState.EXPIRED,
        ActionState.CANCELLED,
        ActionState.POLICY_DENIED,
    ):
        terminal_row: list[dict[str, str]] = []
        if callbacks.audit:
            terminal_row.append({"text": "Xem nhật ký kiểm toán", "callback_data": callbacks.audit})
        if callbacks.continue_discussion:
            terminal_row.append({"text": "Tiếp tục thảo luận", "callback_data": callbacks.continue_discussion})
        if terminal_row:
            inline_keyboard.append(terminal_row)

    reply_markup = {"inline_keyboard": inline_keyboard} if inline_keyboard else None
    return TelegramView(text=text, reply_markup=reply_markup)


def render_approval_confirmation(
    request: ActionRequest,
    confirm_callback: str,
    cancel_callback: str,
    operator_label: str,
) -> TelegramView:
    """Render the second-step approval confirmation prompt."""
    localized_title = ACTION_LOCALIZED_TITLES.get(request.action_name, request.action_name)
    risk_label = RISK_BADGES.get(request.risk, request.risk.value.upper())
    short_fp = request.fingerprint[:8]

    text = (
        "⚠️ <b>Xác nhận phê duyệt hành động</b>\n\n"
        f"👤 Kỹ sư yêu cầu: <b>{html.escape(operator_label)}</b>\n"
        f"🛠️ Hành động: <b>{html.escape(localized_title)}</b> (<code>{html.escape(request.action_name)}</code>)\n"
        f"🎯 Mục tiêu: <b>{html.escape(request.target_summary)}</b>\n"
        f"🛡️ Rủi ro: <b>{risk_label}</b>\n"
        f"🔑 Mã xác thực (Fingerprint): <code>{short_fp}</code>\n\n"
        "⚠️ <i>Hành động này sẽ làm thay đổi trạng thái hệ thống. Bạn có chắc chắn muốn thực hiện?</i>"
    )

    reply_markup = {
        "inline_keyboard": [
            [{"text": "Xác nhận phê duyệt", "callback_data": confirm_callback}],
            [{"text": "Quay lại", "callback_data": cancel_callback}],
        ]
    }
    return TelegramView(text=text, reply_markup=reply_markup)


def render_rejection_reasons(callbacks: Mapping[str, str]) -> TelegramView:
    """Render rejection reasons inline keyboard."""
    text = "🚫 <b>Từ chối hành động</b>\n\nVui lòng chọn lý do từ chối:"
    keyboard: list[list[dict[str, str]]] = []

    for code, cb_data in callbacks.items():
        label = REJECTION_REASON_LABELS.get(code, code)
        keyboard.append([{"text": label, "callback_data": cb_data}])

    return TelegramView(text=text, reply_markup={"inline_keyboard": keyboard})

"""Pure Telegram menu and navigation presenters for Guided Command Center."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import html
from typing import Any, Sequence

from aiops_its.actions.domain import ActionRequest
from aiops_its.chat_sessions.domain import ChatSession
from aiops_its.notifications.telegram import incident_keyboard_rows
from aiops_its.targets.models import OperationalTargetSummary
from aiops_its.telegram_chat.commands import target_callback_token


@dataclass(frozen=True)
class TelegramView:
    text: str
    reply_markup: dict[str, Any] | None = None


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


def render_command_center(
    current_target: OperationalTargetSummary | None,
    incident_count: int,
    pending_count: int,
    *,
    its_enabled: bool = False,
) -> TelegramView:
    """Render the main Guided Command Center dashboard."""
    if current_target is not None:
        target_line = f"🎯 Mục tiêu: <b>{html.escape(current_target.target_id)}</b> ({html.escape(current_target.observed_state)})"
    else:
        target_line = "🎯 Mục tiêu: <i>Chưa chọn mục tiêu</i>"

    text = (
        "🧭 <b>AIOps-ITS · Trung tâm vận hành</b>\n\n"
        f"{target_line}\n"
        f"🚨 Sự cố đang mở: <b>{incident_count}</b>\n"
        f"⏳ Hành động chờ duyệt: <b>{pending_count}</b>\n\n"
        + ("📡 Tình trạng ITS: camera, cảm biến, tủ, switch, uplink\n\n" if its_enabled else "")
        + "👇 <i>Chọn sự cố để AI đề xuất xử lý, hoặc duyệt hành động đang chờ.</i>"
    )

    reply_markup = {
        "inline_keyboard": [
            [
                {"text": f"🚨 Sự cố · {incident_count}", "callback_data": "menu:incidents"},
                {"text": f"⏳ Chờ duyệt · {pending_count}", "callback_data": "menu:pending"},
            ],
            [
                {"text": "🎯 Mục tiêu", "callback_data": "menu:targets"},
                {"text": "🆕 Phiên mới", "callback_data": "menu:new"},
            ],
        ]
    }
    if its_enabled:
        reply_markup["inline_keyboard"].append([{"text": "📡 Tình trạng ITS", "callback_data": "menu:its"}])
    return TelegramView(text=text, reply_markup=reply_markup)


def render_target_list(targets: Sequence[OperationalTargetSummary]) -> TelegramView:
    """Render list of operational targets as inline buttons."""
    if not targets:
        return TelegramView(
            text="🎯 <b>Mục tiêu vận hành</b>\n\nKhông có mục tiêu nào khả dụng.",
            reply_markup={
                "inline_keyboard": [[{"text": "« Quay lại", "callback_data": "menu:center"}]]
            },
        )

    lines = ["🎯 <b>Mục tiêu vận hành</b>\n", "Chọn một mục tiêu để bắt đầu phiên làm việc:\n"]
    keyboard: list[list[dict[str, str]]] = []

    for target in targets:
        token = target_callback_token(target.target_id)
        btn_text = f"{target.target_id} ({target.observed_state})"
        if len(btn_text) > 40:
            btn_text = f"{target.target_id[:30]}… ({target.observed_state})"
        keyboard.append([{"text": btn_text, "callback_data": f"nav:target:{token}"}])

    keyboard.append([{"text": "« Quay lại", "callback_data": "menu:center"}])
    return TelegramView(text="\n".join(lines), reply_markup={"inline_keyboard": keyboard})


def render_incident_list(sessions: Sequence[ChatSession]) -> TelegramView:
    """Render list of open incident sessions as inline buttons."""
    if not sessions:
        return TelegramView(
            text="🚨 <b>Sự cố đang mở</b>\n\nKhông có sự cố nào đang mở.",
            reply_markup={
                "inline_keyboard": [[{"text": "« Quay lại", "callback_data": "menu:center"}]]
            },
        )

    lines = ["🚨 <b>Sự cố đang mở</b>\n", "Chọn một sự cố để xem và xử lý:\n"]
    keyboard: list[list[dict[str, str]]] = []

    for session in sessions:
        title = session.title or f"Sự cố {session.incident_id or session.id[:8]}"
        btn_text = f"🔴 {title}" if len(title) <= 38 else f"🔴 {title[:35]}…"
        keyboard.append([{"text": btn_text, "callback_data": f"nav:incident:{session.id}"}])

    keyboard.append([{"text": "« Quay lại", "callback_data": "menu:center"}])
    return TelegramView(text="\n".join(lines), reply_markup={"inline_keyboard": keyboard})


def render_pending_actions(actions: Sequence[ActionRequest], now: datetime) -> TelegramView:
    """Render list of pending actions awaiting approval."""
    if not actions:
        return TelegramView(
            text="⏳ <b>Hành động chờ duyệt</b>\n\nKhông có hành động nào chờ duyệt.",
            reply_markup={
                "inline_keyboard": [[{"text": "« Quay lại", "callback_data": "menu:center"}]]
            },
        )

    lines = ["⏳ <b>Hành động chờ duyệt</b>\n"]
    keyboard: list[list[dict[str, str]]] = []

    for idx, action in enumerate(actions[:5], 1):
        remaining = _format_remaining_time(action.expires_at, now)
        lines.append(
            f"{idx}. <b>{html.escape(action.action_name)}</b> · {html.escape(action.target_summary)} "
            f"({html.escape(action.risk.value.upper())}, {remaining})"
        )
        btn_text = f"⚡ {action.action_name} · {action.target_summary}"
        if len(btn_text) > 40:
            btn_text = f"{btn_text[:37]}…"
        keyboard.append([{"text": btn_text, "callback_data": f"nav:action:{action.id}"}])

    keyboard.append([{"text": "« Quay lại", "callback_data": "menu:center"}])
    return TelegramView(text="\n".join(lines), reply_markup={"inline_keyboard": keyboard})


def render_incident_card(
    session: ChatSession,
    *,
    its: bool,
    opened_at: datetime | None = None,
    now: datetime | None = None,
) -> TelegramView:
    """One incident with its human-in-the-loop buttons; replies to it reach the incident session."""
    title = session.title or f"Sự cố {session.incident_id or session.id[:8]}"
    lines = [
        f"🚨 <b>{html.escape(title)}</b>",
        "",
        f"🧭 Domain: {'🚦 ITS hiện trường' if its else '☁️ Cloud / Kubernetes'}",
    ]
    if opened_at is not None:
        opened = opened_at if opened_at.tzinfo else opened_at.replace(tzinfo=timezone.utc)
        minutes = max(0, int(((now or datetime.now(timezone.utc)) - opened).total_seconds() // 60))
        age = f"{minutes // 60}h {minutes % 60}m" if minutes >= 60 else f"{minutes}m"
        lines.append(f"🕒 Mở lúc: {opened:%H:%M %d/%m} UTC (cách đây {age})")
    lines += [
        "",
        "💡 <i>AI chỉ đưa khuyến nghị cho đội hiện trường.</i>"
        if its
        else "🛠 <i>AI đề xuất hành động — mọi thay đổi đều cần bạn phê duyệt.</i>",
        "↩️ <i>Hoặc trả lời (Reply) tin nhắn này để hỏi AI.</i>",
    ]
    keyboard = incident_keyboard_rows(session.id, its=its)
    keyboard.append([{"text": "« Danh sách sự cố", "callback_data": "menu:incidents"}])
    return TelegramView(text="\n".join(lines), reply_markup={"inline_keyboard": keyboard})

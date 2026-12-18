"""Service for Telegram action card approvals, rejections, and details."""

from __future__ import annotations

from datetime import datetime, timezone
import html
import json
import logging
import re
from typing import Any, Mapping

from k8s_incident_agent.actions.domain import ActionRequest, ActionRisk, ActionState
from k8s_incident_agent.actions.repository import ActionConflictError, ActionRepository
from k8s_incident_agent.notifications.telegram import TelegramClient
from k8s_incident_agent.telegram_chat.action_integration import build_runtime_action_service
from k8s_incident_agent.telegram_chat.action_models import (
    CallbackIntent,
    TelegramActionCallbackModel,
    TelegramActionCardModel,
)
from k8s_incident_agent.telegram_chat.action_presenter import (
    ACTION_LOCALIZED_TITLES,
    RISK_BADGES,
    STATE_HEADERS,
    _safe_truncate,
    _sanitize_and_escape,
    render_approval_confirmation,
    render_rejection_reasons,
)
from k8s_incident_agent.telegram_chat.action_repository import (
    ActionCardError,
    CallbackConsumed,
    CallbackError,
    CallbackExpired,
    CallbackMessageMismatch,
    CallbackNotFound,
    CallbackUserMismatch,
    TelegramActionCardRepository,
)
from k8s_incident_agent.telegram_chat.authorization import TelegramOperatorAuthorizer
from k8s_incident_agent.telegram_chat.persistence import TelegramChatUpdateModel
from k8s_incident_agent.platform_kernel.mongo import commit_unit, open_db

AsyncSession = Any

logger = logging.getLogger(__name__)

_SECRET_KEY_PATTERN = re.compile(
    r"(token|secret|password|authorization|api_key|credential)", re.IGNORECASE
)


def _redact_dict(d: Mapping[str, Any] | None, max_items: int = 20) -> dict[str, Any]:
    if not d:
        return {}
    redacted: dict[str, Any] = {}
    items = list(d.items())[:max_items]
    for k, v in items:
        if _SECRET_KEY_PATTERN.search(str(k)):
            redacted[str(k)] = "[REDACTED]"
        elif isinstance(v, dict):
            redacted[str(k)] = _redact_dict(v, max_items=max_items)
        elif isinstance(v, str) and _SECRET_KEY_PATTERN.search(v):
            redacted[str(k)] = "[REDACTED]"
        else:
            redacted[str(k)] = v
    if len(d) > max_items:
        redacted["..."] = f"[{len(d) - max_items} mục khác đã ẩn]"
    return redacted


class TelegramActionDecisionService:
    def __init__(
        self,
        session_factory: Any,
        telegram_client: TelegramClient,
        authorizer: TelegramOperatorAuthorizer,
        *,
        now_fn: Any | None = None,
    ) -> None:
        self.session_factory = session_factory
        self.telegram_client = telegram_client
        self.authorizer = authorizer
        self.now = now_fn or (lambda: datetime.now(timezone.utc))

    async def handle(self, update: TelegramChatUpdateModel) -> TelegramChatUpdateModel:
        if not update.callback_data or not update.callback_data.startswith("ac:"):
            return update

        token_id = update.callback_data[3:]

        async with open_db(self.session_factory) as session:
            card_repo = TelegramActionCardRepository(session)
            try:
                callback = await card_repo.resolve_callback(token_id)
            except CallbackNotFound:
                await self.telegram_client.answer_callback_query(
                    update.callback_query_id or "",
                    text="Yêu cầu không tồn tại hoặc đã hết hạn.",
                )
                return update

            card = await card_repo.get_by_id(callback.card_id)
            if card is None:
                await self.telegram_client.answer_callback_query(
                    update.callback_query_id or "",
                    text="Thẻ hành động không tồn tại.",
                )
                return update

            action_repo = ActionRepository(session)
            request = await action_repo.get(card.action_request_id)
            if request is None:
                await self.telegram_client.answer_callback_query(
                    update.callback_query_id or "",
                    text="Hành động không tồn tại.",
                )
                return update

            # 1. Authorizer check for decisions
            if callback.intent in (
                CallbackIntent.APPROVE_BEGIN.value,
                CallbackIntent.APPROVE_CONFIRM.value,
                CallbackIntent.APPROVE_CANCEL.value,
                CallbackIntent.REJECT_BEGIN.value,
                CallbackIntent.REJECT_REASON.value,
            ):
                if not self.authorizer.can_approve(update.user_id):
                    await self.telegram_client.answer_callback_query(
                        update.callback_query_id or "",
                        text="Bạn không có quyền phê duyệt hành động này.",
                    )
                    return update

            # 2. Chat / Forwarded message check
            if card.chat_id != update.chat_id:
                await self.telegram_client.answer_callback_query(
                    update.callback_query_id or "",
                    text="Không thể thao tác trên tin nhắn được chuyển tiếp hoặc sai nhóm chat.",
                )
                return update

            # 3. Message snapshot check
            if (
                callback.card_message_id_snapshot is not None
                and update.message_id is not None
                and callback.intent in (
                    CallbackIntent.APPROVE_BEGIN.value,
                    CallbackIntent.REJECT_BEGIN.value,
                    CallbackIntent.VIEW_DETAIL.value,
                )
                and callback.card_message_id_snapshot != update.message_id
            ):
                await self.telegram_client.answer_callback_query(
                    update.callback_query_id or "",
                    text="Thao tác trên tin nhắn cũ không hợp lệ.",
                )
                return update

            if (
                callback.prompt_message_id is not None
                and update.message_id is not None
                and callback.intent in (
                    CallbackIntent.APPROVE_CONFIRM.value,
                    CallbackIntent.APPROVE_CANCEL.value,
                )
                and callback.prompt_message_id != update.message_id
            ):
                await self.telegram_client.answer_callback_query(
                    update.callback_query_id or "",
                    text="Thao tác trên tin nhắn cũ không hợp lệ.",
                )
                return update

            # 4. Fingerprint snapshot check
            if callback.action_fingerprint_snapshot != request.fingerprint:
                await self.telegram_client.answer_callback_query(
                    update.callback_query_id or "",
                    text="Mã xác thực hành động không khớp (nội dung hành động đã thay đổi).",
                )
                return update

            # 5. Expiration check
            now = self.now()
            cb_exp = (
                callback.expires_at
                if callback.expires_at.tzinfo
                else callback.expires_at.replace(tzinfo=timezone.utc)
            )
            req_exp = (
                request.expires_at
                if request.expires_at.tzinfo
                else request.expires_at.replace(tzinfo=timezone.utc)
            )
            if cb_exp <= now or req_exp <= now:
                await self.telegram_client.answer_callback_query(
                    update.callback_query_id or "",
                    text="Hành động hoặc yêu cầu đã hết hạn.",
                )
                return update

            # 6. Bound user check
            if callback.bound_user_id is not None and callback.bound_user_id != update.user_id:
                await self.telegram_client.answer_callback_query(
                    update.callback_query_id or "",
                    text="Bạn không phải người khởi tạo yêu cầu này.",
                )
                return update

            # 7. State conflict check for mutating operations
            if callback.intent in (
                CallbackIntent.APPROVE_BEGIN.value,
                CallbackIntent.APPROVE_CONFIRM.value,
                CallbackIntent.REJECT_BEGIN.value,
                CallbackIntent.REJECT_REASON.value,
            ):
                if request.state != ActionState.AWAITING_APPROVAL:
                    await self.telegram_client.answer_callback_query(
                        update.callback_query_id or "",
                        text=f"Hành động đã được xử lý trước đó (trạng thái: {request.state.value}).",
                    )
                    return update

            # Dispatch to intent handlers
            if callback.intent == CallbackIntent.VIEW_DETAIL.value:
                await self._handle_view_detail(session, update, callback, card, request)
            elif callback.intent == CallbackIntent.APPROVE_BEGIN.value:
                await self._handle_approve_begin(session, update, callback, card, request)
            elif callback.intent == CallbackIntent.APPROVE_CONFIRM.value:
                await self._handle_approve_confirm(session, update, callback, card, request)
            elif callback.intent == CallbackIntent.APPROVE_CANCEL.value:
                await self._handle_approve_cancel(session, update, callback, card, request)
            elif callback.intent == CallbackIntent.REJECT_BEGIN.value:
                await self._handle_reject_begin(session, update, callback, card, request)
            elif callback.intent == CallbackIntent.REJECT_REASON.value:
                await self._handle_reject_reason(session, update, callback, card, request)

        return update

    async def _handle_view_detail(
        self,
        session: AsyncSession,
        update: TelegramChatUpdateModel,
        callback: TelegramActionCallbackModel,
        card: TelegramActionCardModel,
        request: ActionRequest,
    ) -> None:
        await self.telegram_client.answer_callback_query(
            update.callback_query_id or "", text="Chi tiết hành động"
        )
        localized_title = ACTION_LOCALIZED_TITLES.get(request.action_name, request.action_name)
        risk_label = RISK_BADGES.get(request.risk, request.risk.value.upper())
        state_header = STATE_HEADERS.get(request.state, request.state.value)

        redacted_args = _redact_dict(request.arguments)
        redacted_preconds = _redact_dict(request.preconditions)

        lines = [
            f"<b>🔍 Chi tiết hành động: {html.escape(localized_title)}</b>\n",
            f"🛠️ Tên kỹ thuật: <code>{html.escape(request.action_name)}</code> (v{html.escape(request.action_version)})",
            f"🎯 Mục tiêu: <b>{html.escape(request.target_summary)}</b>",
            f"📊 Trạng thái: <b>{html.escape(state_header)}</b>",
            f"🛡️ Rủi ro: <b>{risk_label}</b>",
            f"📝 Lý do: {_sanitize_and_escape(request.reason)}",
        ]
        if request.expected_impact:
            lines.append(f"💥 Tác động dự kiến: {_sanitize_and_escape(request.expected_impact)}")
        if request.blast_radius:
            lines.append(f"🌐 Phạm vi ảnh hưởng: {_sanitize_and_escape(request.blast_radius)}")
        if request.planned_verification:
            lines.append(f"🔍 Kiểm chứng dự kiến: {_sanitize_and_escape(request.planned_verification)}")
        if request.rollback_guidance:
            lines.append(f"🔄 Hướng dẫn Rollback: {_sanitize_and_escape(request.rollback_guidance)}")

        lines.append(
            f"\n📦 <b>Tham số thực thi:</b>\n<pre>{html.escape(json.dumps(redacted_args, ensure_ascii=False, indent=2))}</pre>"
        )
        if redacted_preconds:
            lines.append(
                f"\n📋 <b>Điều kiện tiên quyết:</b>\n<pre>{html.escape(json.dumps(redacted_preconds, ensure_ascii=False, indent=2))}</pre>"
            )

        lines.append(
            f"\n🔑 <b>Mã xác thực đầy đủ (Fingerprint):</b>\n<code>{html.escape(request.fingerprint)}</code>"
        )

        text = "\n".join(lines)
        text = _safe_truncate(text, max_length=3800)

        await self.telegram_client.send_message(
            chat_id=str(update.chat_id),
            text=text,
            reply_to_message_id=str(update.message_id) if update.message_id else None,
            reply_markup=None,
            parse_mode="HTML",
        )

    async def _handle_approve_begin(
        self,
        session: AsyncSession,
        update: TelegramChatUpdateModel,
        callback: TelegramActionCallbackModel,
        card: TelegramActionCardModel,
        request: ActionRequest,
    ) -> None:
        card_repo = TelegramActionCardRepository(session)
        now = self.now()

        confirm_cb = await card_repo.create_callback(
            card.id,
            intent=CallbackIntent.APPROVE_CONFIRM,
            bound_user_id=update.user_id,
            fingerprint=request.fingerprint,
            expires_at=request.expires_at,
            card_message_id_snapshot=card.message_id,
            now=now,
        )
        cancel_cb = await card_repo.create_callback(
            card.id,
            intent=CallbackIntent.APPROVE_CANCEL,
            bound_user_id=update.user_id,
            fingerprint=request.fingerprint,
            expires_at=request.expires_at,
            card_message_id_snapshot=card.message_id,
            now=now,
        )
        await commit_unit(session)

        operator_label = f"@{update.username}" if update.username else f"User {update.user_id}"
        view = render_approval_confirmation(
            request,
            confirm_callback=f"ac:{confirm_cb.id}",
            cancel_callback=f"ac:{cancel_cb.id}",
            operator_label=operator_label,
        )

        receipt = await self.telegram_client.send_message(
            chat_id=str(update.chat_id),
            text=view.text,
            reply_to_message_id=str(update.message_id) if update.message_id else None,
            reply_markup=view.reply_markup,
            parse_mode="HTML",
        )

        if receipt and receipt.message_id:
            prompt_msg_id = int(receipt.message_id)
            confirm_cb.prompt_message_id = prompt_msg_id
            cancel_cb.prompt_message_id = prompt_msg_id
            await commit_unit(session)

        await self.telegram_client.answer_callback_query(
            update.callback_query_id or "", text="Vui lòng xác nhận phê duyệt"
        )

    async def _handle_approve_confirm(
        self,
        session: AsyncSession,
        update: TelegramChatUpdateModel,
        callback: TelegramActionCallbackModel,
        card: TelegramActionCardModel,
        request: ActionRequest,
    ) -> None:
        card_repo = TelegramActionCardRepository(session)
        now = self.now()

        try:
            await card_repo.consume_callback(
                callback.id,
                user_id=update.user_id,
                now=now,
            )
        except CallbackConsumed:
            await self.telegram_client.answer_callback_query(
                update.callback_query_id or "",
                text="Hành động đã được phê duyệt trước đó.",
            )
            return
        except CallbackError as exc:
            await self.telegram_client.answer_callback_query(
                update.callback_query_id or "",
                text=f"Yêu cầu không hợp lệ: {exc}",
            )
            return

        runtime_service = build_runtime_action_service(session)
        actor_id = self.authorizer.actor_id(update.user_id)
        try:
            await runtime_service.approve(
                request.id,
                fingerprint=request.fingerprint,
                actor_id=actor_id,
                reason="Approved via Telegram action card",
            )
        except ActionConflictError as exc:
            await self.telegram_client.answer_callback_query(
                update.callback_query_id or "",
                text=f"Xung đột trạng thái: {exc}",
            )
            return

        if update.message_id:
            operator_label = f"@{update.username}" if update.username else f"User {update.user_id}"
            await self.telegram_client.edit_message(
                chat_id=str(update.chat_id),
                message_id=str(update.message_id),
                text=f"✅ <b>Hành động đã được phê duyệt thành công</b> bởi {html.escape(operator_label)}.\n\n⏳ Hệ thống đang tiến hành thực thi.",
                reply_markup={"inline_keyboard": []},
                parse_mode="HTML",
            )

        await self.telegram_client.answer_callback_query(
            update.callback_query_id or "",
            text="Hành động đã được phê duyệt.",
        )

    async def _handle_approve_cancel(
        self,
        session: AsyncSession,
        update: TelegramChatUpdateModel,
        callback: TelegramActionCallbackModel,
        card: TelegramActionCardModel,
        request: ActionRequest,
    ) -> None:
        card_repo = TelegramActionCardRepository(session)
        now = self.now()

        try:
            await card_repo.consume_callback(callback.id, user_id=update.user_id, now=now)
        except CallbackError:
            pass

        if callback.prompt_message_id:
            await card_repo.callbacks_col.update_many(
                {
                    "card_id": str(card.id),
                    "prompt_message_id": int(callback.prompt_message_id),
                    "intent": CallbackIntent.APPROVE_CONFIRM.value,
                    "consumed_at": None,
                },
                {"$set": {"consumed_at": now}},
            )
        await commit_unit(session)

        if update.message_id:
            await self.telegram_client.edit_message(
                chat_id=str(update.chat_id),
                message_id=str(update.message_id),
                text="🛑 <b>Đã hủy xác nhận phê duyệt.</b>",
                reply_markup={"inline_keyboard": []},
                parse_mode="HTML",
            )

        await self.telegram_client.answer_callback_query(
            update.callback_query_id or "",
            text="Đã hủy xác nhận phê duyệt.",
        )

    async def _handle_reject_begin(
        self,
        session: AsyncSession,
        update: TelegramChatUpdateModel,
        callback: TelegramActionCallbackModel,
        card: TelegramActionCardModel,
        request: ActionRequest,
    ) -> None:
        card_repo = TelegramActionCardRepository(session)
        now = self.now()

        reasons_map = {
            "insufficient_evidence": "INSUFFICIENT_EVIDENCE",
            "wrong_target": "WRONG_TARGET",
            "high_risk": "RISK_TOO_HIGH",
            "custom": "CUSTOM",
        }
        callbacks_payload: dict[str, str] = {}
        created_cbs = []
        for key, code in reasons_map.items():
            cb = await card_repo.create_callback(
                card.id,
                intent=CallbackIntent.REJECT_REASON,
                bound_user_id=update.user_id,
                reason_code=code,
                fingerprint=request.fingerprint,
                expires_at=request.expires_at,
                card_message_id_snapshot=card.message_id,
                now=now,
            )
            created_cbs.append(cb)
            callbacks_payload[key] = f"ac:{cb.id}"
        await commit_unit(session)

        view = render_rejection_reasons(callbacks_payload)
        receipt = await self.telegram_client.send_message(
            chat_id=str(update.chat_id),
            text=view.text,
            reply_to_message_id=str(update.message_id) if update.message_id else None,
            reply_markup=view.reply_markup,
            parse_mode="HTML",
        )
        if receipt and receipt.message_id:
            prompt_msg_id = int(receipt.message_id)
            for cb in created_cbs:
                cb.prompt_message_id = prompt_msg_id
            await commit_unit(session)

        await self.telegram_client.answer_callback_query(
            update.callback_query_id or "", text="Vui lòng chọn lý do từ chối"
        )

    async def _handle_reject_reason(
        self,
        session: AsyncSession,
        update: TelegramChatUpdateModel,
        callback: TelegramActionCallbackModel,
        card: TelegramActionCardModel,
        request: ActionRequest,
    ) -> None:
        card_repo = TelegramActionCardRepository(session)
        now = self.now()

        if callback.reason_code == "CUSTOM":
            text = f"Vui lòng nhập lý do từ chối (3-512 ký tự) cho hành động <code>{html.escape(request.action_name)}</code>:"
            receipt = await self.telegram_client.send_message(
                chat_id=str(update.chat_id),
                text=text,
                reply_to_message_id=str(update.message_id) if update.message_id else None,
                reply_markup={"force_reply": True, "selective": True},
                parse_mode="HTML",
            )
            if receipt and receipt.message_id:
                callback.prompt_message_id = int(receipt.message_id)
                await commit_unit(session)
            await self.telegram_client.answer_callback_query(
                update.callback_query_id or "", text="Vui lòng nhập lý do từ chối"
            )
            return

        try:
            await card_repo.consume_callback(callback.id, user_id=update.user_id, now=now)
        except CallbackConsumed:
            await self.telegram_client.answer_callback_query(
                update.callback_query_id or "", text="Hành động đã được xử lý trước đó."
            )
            return
        except CallbackError as exc:
            await self.telegram_client.answer_callback_query(
                update.callback_query_id or "", text=f"Yêu cầu không hợp lệ: {exc}"
            )
            return

        fixed_reasons = {
            "INSUFFICIENT_EVIDENCE": "Chưa đủ bằng chứng",
            "WRONG_TARGET": "Sai target",
            "RISK_TOO_HIGH": "Rủi ro quá cao",
        }
        reason_label = fixed_reasons.get(
            callback.reason_code or "", callback.reason_code or "Rejected"
        )
        full_reason = f"Rejected via Telegram: {reason_label}"

        runtime_service = build_runtime_action_service(session)
        actor_id = self.authorizer.actor_id(update.user_id)
        await runtime_service.reject(
            request.id,
            fingerprint=request.fingerprint,
            actor_id=actor_id,
            reason=full_reason,
        )

        if update.message_id:
            await self.telegram_client.edit_message(
                chat_id=str(update.chat_id),
                message_id=str(update.message_id),
                text=f"🚫 <b>Đã từ chối hành động</b> với lý do: <i>{html.escape(reason_label)}</i>.",
                reply_markup={"inline_keyboard": []},
                parse_mode="HTML",
            )

        await self.telegram_client.answer_callback_query(
            update.callback_query_id or "", text=f"Đã từ chối: {reason_label}"
        )

    async def handle_reason_reply(self, update: TelegramChatUpdateModel) -> bool:
        if not update.reply_to_message_id or not update.text:
            return False

        async with open_db(self.session_factory) as session:
            card_repo = TelegramActionCardRepository(session)
            match = await card_repo.find_pending_reason_reply(
                chat_id=update.chat_id,
                user_id=update.user_id,
                reply_to_message_id=update.reply_to_message_id,
            )
            if match is None:
                return False

            callback, card = match
            action_repo = ActionRepository(session)
            request = await action_repo.get(card.action_request_id)
            if request is None:
                return False

            if not self.authorizer.can_approve(update.user_id):
                await self.telegram_client.send_message(
                    chat_id=str(update.chat_id),
                    text="Bạn không có quyền phê duyệt hoặc từ chối hành động này.",
                    reply_to_message_id=str(update.message_id) if update.message_id else None,
                    parse_mode="HTML",
                )
                return True

            reason_text = (update.text or "").strip()
            if len(reason_text) < 3 or len(reason_text) > 512:
                await self.telegram_client.send_message(
                    chat_id=str(update.chat_id),
                    text="Lý do từ chối phải từ 3 đến 512 ký tự. Vui lòng thử lại bằng cách trả lời lại tin nhắn yêu cầu lý do.",
                    reply_to_message_id=str(update.message_id) if update.message_id else None,
                    parse_mode="HTML",
                )
                return True

            now = self.now()
            await card_repo.consume_callback(callback.id, user_id=update.user_id, now=now)

            runtime_service = build_runtime_action_service(session)
            actor_id = self.authorizer.actor_id(update.user_id)
            await runtime_service.reject(
                request.id,
                fingerprint=request.fingerprint,
                actor_id=actor_id,
                reason=f"Rejected via Telegram: {reason_text}",
            )

            await self.telegram_client.send_message(
                chat_id=str(update.chat_id),
                text=f"🚫 <b>Đã từ chối hành động</b> <code>{html.escape(request.action_name)}</code> với lý do: <i>{html.escape(reason_text)}</i>.",
                reply_to_message_id=str(update.message_id) if update.message_id else None,
                parse_mode="HTML",
            )
            return True

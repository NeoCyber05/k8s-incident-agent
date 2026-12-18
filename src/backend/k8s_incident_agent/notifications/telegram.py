from dataclasses import dataclass
import html
from typing import Any, Optional
import httpx

from k8s_incident_agent.alerts.domain import AlertRecord, is_predictive
from k8s_incident_agent.platform_kernel.config import settings
from k8s_incident_agent.platform_kernel.observability import get_logger
from k8s_incident_agent.rca.domain import RcaReport

logger = get_logger("k8s_incident_agent.notifications.telegram")


@dataclass
class TelegramDeliveryReceipt:
    message_id: Optional[str]
    status: str  # "SENT" | "RETRYING" | "FAILED"
    error: Optional[str] = None
    retry_after: Optional[float] = None


ALERT_PARSE_MODE = "HTML"
MAX_ALERT_TEXT_LENGTH = 4000

INCIDENT_CALLBACK_PREFIX = "inc:"
INCIDENT_FIX = "fix"
INCIDENT_ADVISE = "advise"
INCIDENT_RCA = "rca"

_SEVERITY_ICON = {"critical": "🟥", "high": "🟧", "warning": "🟨", "medium": "🟨", "low": "🟦", "info": "⬜"}
_RISK_LABEL = {"LOW": "rủi ro thấp", "MEDIUM": "rủi ro trung bình", "HIGH": "rủi ro cao"}


def _esc(value: Any) -> str:
    return html.escape(str(value), quote=False)


def _truncate(text: str, limit: int = MAX_ALERT_TEXT_LENGTH) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _status_line(alert: AlertRecord) -> str:
    if is_predictive(alert) and alert.status.value == "FIRING":
        return f"🟠 <b>CẢNH BÁO SỚM · {_esc(alert.alert_name)}</b>"
    icon = "🔴" if alert.status.value == "FIRING" else "🟢"
    return f"{icon} <b>{_esc(alert.status.value)} · {_esc(alert.alert_name)}</b>"


def _header_lines(alert: AlertRecord) -> list[str]:
    severity = str(alert.severity or "unknown")
    return [
        _status_line(alert),
        "",
        f"🏷 <b>Service:</b> <code>{_esc(alert.service)}</code> · {_esc(alert.environment)}",
        f"{_SEVERITY_ICON.get(severity.lower(), '⬜')} <b>Severity:</b> {_esc(severity.upper())}",
        "🧭 <b>Domain:</b> ☁️ Cloud / Kubernetes",
    ]


def _details_line(alert: AlertRecord, ui_base_url: Optional[str]) -> str:
    base_url = (ui_base_url or settings.UI_BASE_URL).rstrip("/")
    return f"🔗 Chi tiết: {_esc(f'{base_url}/alerts/{alert.id}')}"


def format_initial_message(alert: AlertRecord, ui_base_url: Optional[str] = None) -> str:
    lines = _header_lines(alert)
    if is_predictive(alert):
        lines += ["", "⏳ Chưa có sự cố — xu hướng cho thấy sẽ vượt ngưỡng nếu không xử lý."]
        summary = (alert.annotations or {}).get("summary")
        if summary:
            lines.append(f"<blockquote>📈 Dự báo: {_esc(summary)}</blockquote>")
    lines += ["", "🔄 <i>AI đang phân tích nguyên nhân gốc (RCA)…</i>", "", _details_line(alert, ui_base_url)]
    return _truncate("\n".join(lines).strip())


def _cause_text(top_cause: Optional[dict[str, Any]]) -> str:
    if not top_cause:
        return "Chưa xác định"
    return f"{_esc(top_cause['title'])} <b>({int(top_cause['confidence'] * 100)}%)</b>"


def format_enrichment_message(alert: AlertRecord, report: RcaReport, ui_base_url: Optional[str] = None) -> str:
    top_cause = report.root_causes[0] if report.root_causes else None

    lines = _header_lines(alert)
    lines += ["", "🧠 <b>Nguyên nhân gốc (RCA)</b>", f"<blockquote>{_cause_text(top_cause)}</blockquote>"]
    if report.summary:
        lines += ["📝 <b>Tóm tắt</b>", f"<blockquote expandable>{_esc(report.summary)}</blockquote>"]

    lines.append("🛠 <b>Đề xuất xử lý</b>")
    actions = report.suggested_actions[:3]
    for i, action in enumerate(actions, start=1):
        risk = _RISK_LABEL.get(str(action.get("risk", "")).upper())
        lines.append(f"{i}. {_esc(action['action'])}" + (f" <i>({risk})</i>" if risk else ""))
    if not actions:
        lines.append("<i>Chưa có đề xuất cụ thể.</i>")

    footer = "👇 <i>Chọn thao tác bên dưới — mọi thay đổi hệ thống đều cần phê duyệt.</i>"
    lines += ["", _details_line(alert, ui_base_url), footer]
    return _truncate("\n".join(lines).strip())


def format_resolved_message(
    alert: AlertRecord, report: Optional[RcaReport] = None, ui_base_url: Optional[str] = None
) -> str:
    lines = _header_lines(alert)
    lines += ["", "✅ <b>Sự cố đã được khắc phục</b>"]

    if report:
        if report.root_causes:
            lines.append(f"🧠 RCA: {_cause_text(report.root_causes[0])}")
        if report.summary:
            lines.append(f"<blockquote expandable>{_esc(report.summary)}</blockquote>")

    lines += ["", _details_line(alert, ui_base_url)]
    return _truncate("\n".join(lines).strip())


def build_alert_keyboard(
    alert: AlertRecord,
    session_id: Optional[str],
    *,
    resolved: bool = False,
) -> dict[str, Any] | None:
    """Human-in-the-loop buttons under an alert."""
    if not session_id:
        return None
    return {"inline_keyboard": incident_keyboard_rows(session_id, resolved=resolved)}


def incident_keyboard_rows(session_id: str, *, resolved: bool = False) -> list[list[dict[str, str]]]:
    """Kubernetes incidents can ask the agent for a remediation that goes through the
    two-step approval card.
    """
    discuss = {"text": "💬 Thảo luận", "callback_data": f"discuss:{session_id}"}
    if resolved:
        return [[discuss]]

    def quick(text: str, verb: str) -> dict[str, str]:
        return {"text": text, "callback_data": f"{INCIDENT_CALLBACK_PREFIX}{verb}:{session_id}"}

    return [
        [quick("🛠 AI đề xuất xử lý", INCIDENT_FIX)],
        [quick("🔎 Phân tích sâu", INCIDENT_RCA), discuss],
    ]


def format_telegram_message(alert: AlertRecord, report: RcaReport, ui_base_url: Optional[str] = None) -> str:
    return format_enrichment_message(alert, report, ui_base_url=ui_base_url)


class TelegramClient:
    def __init__(
        self,
        bot_token: Optional[str] = None,
        *,
        base_url: Optional[str] = None,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout: float = 10.0,
    ):
        self.bot_token = bot_token or settings.TELEGRAM_BOT_TOKEN
        self.base_url = f"{(base_url or settings.TELEGRAM_API_BASE_URL).rstrip('/')}/bot{self.bot_token}"
        self.transport = transport
        self.timeout = timeout

    def _redact(self, value: str) -> str:
        return value.replace(self.bot_token, "[redacted]") if self.bot_token else value

    async def _message_request(self, method: str, payload: dict[str, Any]) -> TelegramDeliveryReceipt:
        url = f"{self.base_url}/{method}"
        try:
            async with httpx.AsyncClient(timeout=self.timeout, transport=self.transport) as client:
                response = await client.post(url, json=payload)
        except Exception as exc:
            error = self._redact(str(exc)) or type(exc).__name__
            logger.error(f"Telegram network error: {error}")
            return TelegramDeliveryReceipt(
                message_id=None,
                status="RETRYING",
                error=f"Network error: {error}",
            )

        data: dict[str, Any] = {}
        try:
            data = response.json()
        except ValueError:
            data = {}

        if response.status_code == 200 and data.get("ok", True):
            result = data.get("result")
            if isinstance(result, bool) and result:
                message_id = str(payload.get("message_id", "unknown"))
            elif isinstance(result, dict):
                message_id = str(result.get("message_id", payload.get("message_id", "unknown")))
            else:
                message_id = str(payload.get("message_id", "unknown"))
            return TelegramDeliveryReceipt(message_id=message_id, status="SENT")

        description = self._redact(str(data.get("description") or response.text[:200]))
        if method == "editMessageText" and "message is not modified" in description.casefold():
            return TelegramDeliveryReceipt(
                message_id=str(payload.get("message_id")), status="SENT"
            )
        if response.status_code == 429:
            retry_after = data.get("parameters", {}).get("retry_after")
            return TelegramDeliveryReceipt(
                message_id=None,
                status="RETRYING",
                error="Rate limited by Telegram API (429)",
                retry_after=float(retry_after) if retry_after is not None else None,
            )
        if 400 <= response.status_code < 500:
            return TelegramDeliveryReceipt(
                message_id=None,
                status="FAILED",
                error=f"Telegram API rejected request ({response.status_code}): {description}",
            )
        return TelegramDeliveryReceipt(
            message_id=None,
            status="RETRYING",
            error=f"Telegram server error ({response.status_code})",
        )

    async def send_message(
        self,
        chat_id: str,
        text: str,
        *,
        reply_markup: dict[str, Any] | None = None,
        reply_to_message_id: str | None = None,
        parse_mode: str | None = None,
    ) -> TelegramDeliveryReceipt:
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "text": text,
            "link_preview_options": {"is_disabled": True},
        }
        if parse_mode is not None:
            payload["parse_mode"] = parse_mode
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup
        if reply_to_message_id is not None:
            payload["reply_parameters"] = {"message_id": int(reply_to_message_id)}
        return await self._message_request("sendMessage", payload)

    async def edit_message(
        self,
        chat_id: str,
        message_id: str,
        text: str,
        *,
        reply_markup: dict[str, Any] | None = None,
        parse_mode: str | None = None,
    ) -> TelegramDeliveryReceipt:
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "message_id": int(message_id),
            "text": text,
            "link_preview_options": {"is_disabled": True},
        }
        if parse_mode is not None:
            payload["parse_mode"] = parse_mode
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup
        return await self._message_request("editMessageText", payload)

    async def edit_message_reply_markup(
        self,
        chat_id: str,
        message_id: str,
        reply_markup: dict[str, Any] | None,
    ) -> TelegramDeliveryReceipt:
        return await self._message_request(
            "editMessageReplyMarkup",
            {"chat_id": chat_id, "message_id": int(message_id), "reply_markup": reply_markup},
        )

    async def answer_callback_query(
        self,
        callback_query_id: str,
        text: str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"callback_query_id": callback_query_id}
        if text:
            payload["text"] = text
        return await self._control_request("answerCallbackQuery", payload)

    async def _control_request(
        self, method: str, payload: dict[str, Any], timeout: Optional[float] = None
    ) -> dict[str, Any]:
        req_timeout = timeout or self.timeout
        try:
            async with httpx.AsyncClient(timeout=req_timeout, transport=self.transport) as client:
                response = await client.post(f"{self.base_url}/{method}", json=payload)
        except Exception as exc:
            raise RuntimeError(f"Telegram network error: {self._redact(str(exc)) or type(exc).__name__}") from exc
        try:
            data = response.json()
        except ValueError as exc:
            raise RuntimeError(f"Telegram {method} returned an invalid response") from exc
        if response.status_code != 200 or not data.get("ok"):
            description = self._redact(str(data.get("description", "request failed")))
            raise RuntimeError(f"Telegram {method} failed ({response.status_code}): {description}")
        result = data.get("result")
        return result if isinstance(result, dict) else {"result": result}

    async def get_updates(
        self, offset: Optional[int] = None, limit: int = 100, timeout: int = 5
    ) -> list[dict[str, Any]]:
        payload: dict[str, Any] = {"limit": limit, "timeout": timeout}
        if offset is not None:
            payload["offset"] = offset
        try:
            res = await self._control_request("getUpdates", payload, timeout=float(timeout + 5))
            if isinstance(res, dict) and "result" in res:
                return res["result"] if isinstance(res["result"], list) else []
            if isinstance(res, list):
                return res
        except Exception as exc:
            logger.warning(f"Telegram getUpdates failed: {self._redact(str(exc))}")
        return []

    async def set_webhook(self, url: str, secret_token: str) -> dict[str, Any]:
        return await self._control_request(
            "setWebhook",
            {
                "url": url,
                "secret_token": secret_token,
                "allowed_updates": ["message", "callback_query"],
                "drop_pending_updates": False,
            },
        )

    async def set_my_commands(
        self,
        commands: list[dict[str, str]],
        *,
        scope: dict[str, Any],
        language_code: str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"commands": commands, "scope": scope}
        if language_code:
            payload["language_code"] = language_code
        return await self._control_request(
            "setMyCommands",
            payload,
        )

    async def set_chat_menu_button(
        self,
        chat_id: int,
        *,
        menu_button: dict[str, str],
    ) -> dict[str, Any]:
        return await self._control_request(
            "setChatMenuButton",
            {"chat_id": chat_id, "menu_button": menu_button},
        )

    async def get_webhook_info(self) -> dict[str, Any]:
        return await self._control_request("getWebhookInfo", {})

    async def delete_webhook(self) -> dict[str, Any]:
        return await self._control_request(
            "deleteWebhook", {"drop_pending_updates": False}
        )


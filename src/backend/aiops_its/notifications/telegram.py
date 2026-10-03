from dataclasses import dataclass
from typing import Any, Optional
import httpx

from aiops_its.alerts.domain import AlertRecord, is_predictive
from aiops_its.platform_kernel.config import settings
from aiops_its.platform_kernel.observability import get_logger
from aiops_its.rca.domain import RcaReport

logger = get_logger("aiops_its.notifications.telegram")


@dataclass
class TelegramDeliveryReceipt:
    message_id: Optional[str]
    status: str  # "SENT" | "RETRYING" | "FAILED"
    error: Optional[str] = None
    retry_after: Optional[float] = None


def _status_line(alert: AlertRecord) -> str:
    if is_predictive(alert) and alert.status.value == "FIRING":
        return f"🟠 CẢNH BÁO SỚM — {alert.alert_name}"
    icon = "🔴" if alert.status.value == "FIRING" else "🟢"
    return f"{icon} {alert.status.value} — {alert.alert_name}"


def format_initial_message(alert: AlertRecord, ui_base_url: Optional[str] = None) -> str:
    base_url = (ui_base_url or settings.UI_BASE_URL).rstrip("/")
    lines = [
        _status_line(alert),
        f"Service: {alert.service} / {alert.environment}",
        f"Severity: {alert.severity}",
    ]
    if is_predictive(alert):
        lines.append("Chưa có sự cố — xu hướng cho thấy sẽ vượt ngưỡng nếu không xử lý.")
        summary = (alert.annotations or {}).get("summary")
        if summary:
            lines.append(f"Dự báo: {summary}")
    lines += ["", "Status: RCA in progress...", "", f"Details: {base_url}/alerts/{alert.id}"]
    return "\n".join(lines).strip()


def _symptom_explanation(root_id: str, root_kind: str, radius: Any) -> str | None:
    """Why the downstream devices are down, derived from the topology only."""
    devices = [device for device in radius.devices if device != root_id]
    if not devices:
        return None
    switches = ", ".join(radius.switches) or "the PoE switch"
    listed = ", ".join(devices[:8]) + (f" +{len(devices) - 8}" if len(devices) > 8 else "")
    mechanism = {
        "cabinet": f"{switches} lost power with cabinet {root_id}, so PoE to {listed} dropped",
        "switch": f"{listed} get PoE power and data from {root_id}",
        "uplink": f"{listed} are powered but unreachable: {root_id} carries the backhaul of {switches}",
    }.get(root_kind)
    if mechanism is None:
        return None
    return f"Why: {mechanism}. They are symptoms of {root_id}, not separate faults."


def _its_context_lines(alert: AlertRecord, top_cause: Optional[dict[str, Any]]) -> list[str]:
    """Causal chain and deterministic blast radius for ITS field alerts."""
    if not settings.ITS_MODULE_ENABLED or str((alert.labels or {}).get("domain", "")).lower() != "its":
        return []
    lines: list[str] = []
    chain = list((top_cause or {}).get("causal_chain") or [])
    if chain:
        lines.append("Causal chain:")
        for link in chain[:5]:
            lines.append(f"  {link.get('from_node')} → {link.get('to_node')}: {link.get('mechanism')}")
    try:
        from aiops_its.its.topology import load_configured_topology

        topology = load_configured_topology()
        root = topology.get(str(chain[0].get("from_node"))) if chain else None
        node = root or topology.node_for_labels(alert.labels or {})
        if node is not None:
            radius = topology.blast_radius(node.id)
            devices = ", ".join(radius.devices[:8]) or "—"
            more = f" +{len(radius.devices) - 8}" if len(radius.devices) > 8 else ""
            lines.append(
                f"Blast radius ({node.id}): {len(radius.devices)} device(s) [{devices}{more}] · "
                f"site {', '.join(radius.sites)}"
            )
            if why := _symptom_explanation(node.id, node.kind, radius):
                lines.append(why)
    except Exception as exc:
        logger.warning(f"ITS blast radius unavailable for notification: {exc}")
    return lines


def format_enrichment_message(alert: AlertRecord, report: RcaReport, ui_base_url: Optional[str] = None) -> str:
    base_url = (ui_base_url or settings.UI_BASE_URL).rstrip("/")

    top_cause = report.root_causes[0] if report.root_causes else None
    cause_text = f"{top_cause['title']} ({int(top_cause['confidence'] * 100)}%)" if top_cause else "Undetermined"

    actions_lines = []
    for i, action in enumerate(report.suggested_actions[:3], start=1):
        actions_lines.append(f"{i}. {action['action']}")

    actions_text = "\n".join(actions_lines) if actions_lines else "No specific actions recommended"
    its_lines = _its_context_lines(alert, top_cause)
    its_text = ("\n".join(its_lines) + "\n\n") if its_lines else ""

    msg = f"""{_status_line(alert)}
Service: {alert.service} / {alert.environment}
Severity: {alert.severity}

RCA: {cause_text}
Summary: {report.summary}

{its_text}Suggested next action:
{actions_text}

Details: {base_url}/alerts/{alert.id}"""

    return msg.strip()


def format_resolved_message(
    alert: AlertRecord, report: Optional[RcaReport] = None, ui_base_url: Optional[str] = None
) -> str:
    base_url = (ui_base_url or settings.UI_BASE_URL).rstrip("/")
    status_icon = "🟢"

    lines = [
        f"{status_icon} RESOLVED — {alert.alert_name}",
        f"Service: {alert.service} / {alert.environment}",
        f"Severity: {alert.severity}",
        "",
        "Status: Incident resolved",
    ]

    if report:
        if report.root_causes:
            top_cause = report.root_causes[0]
            lines.append(f"RCA: {top_cause['title']} ({int(top_cause['confidence'] * 100)}%)")
        if report.summary:
            lines.append(f"Summary: {report.summary}")

    lines.append("")
    lines.append(f"Details: {base_url}/alerts/{alert.id}")

    return "\n".join(lines).strip()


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


from dataclasses import dataclass
from typing import Optional
import httpx

from aiops_its.alerts.domain import AlertRecord
from aiops_its.platform_kernel.config import settings
from aiops_its.platform_kernel.observability import get_logger
from aiops_its.rca.domain import RcaReport

logger = get_logger("aiops_its.notifications.telegram")


@dataclass
class TelegramDeliveryReceipt:
    message_id: Optional[str]
    status: str  # "SENT" | "RETRYING" | "FAILED"
    error: Optional[str] = None


def format_telegram_message(alert: AlertRecord, report: RcaReport, ui_base_url: Optional[str] = None) -> str:
    base_url = (ui_base_url or settings.UI_BASE_URL).rstrip("/")
    status_icon = "🔴" if alert.status.value == "FIRING" else "🟢"

    top_cause = report.root_causes[0] if report.root_causes else None
    cause_text = f"{top_cause['title']} ({int(top_cause['confidence'] * 100)}%)" if top_cause else "Undetermined"

    actions_lines = []
    for i, action in enumerate(report.suggested_actions[:3], start=1):
        actions_lines.append(f"{i}. {action['action']}")

    actions_text = "\n".join(actions_lines) if actions_lines else "No specific actions recommended"

    msg = f"""{status_icon} {alert.status.value} — {alert.alert_name}
Service: {alert.service} / {alert.environment}
Severity: {alert.severity}

RCA: {cause_text}
Summary: {report.summary}

Suggested next action:
{actions_text}

Details: {base_url}/alerts/{alert.id}"""

    return msg.strip()


class TelegramClient:
    def __init__(self, bot_token: Optional[str] = None):
        self.bot_token = bot_token or settings.TELEGRAM_BOT_TOKEN
        self.base_url = f"https://api.telegram.org/bot{self.bot_token}"

    async def send_message(self, chat_id: str, text: str) -> TelegramDeliveryReceipt:
        url = f"{self.base_url}/sendMessage"
        payload = {
            "chat_id": chat_id,
            "text": text,
            "disable_web_page_preview": False,
        }

        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post(url, json=payload)

            if resp.status_code == 200:
                data = resp.json()
                msg_id = str(data.get("result", {}).get("message_id", "unknown"))
                return TelegramDeliveryReceipt(message_id=msg_id, status="SENT", error=None)

            if resp.status_code == 429:
                return TelegramDeliveryReceipt(
                    message_id=None,
                    status="RETRYING",
                    error="Rate limited by Telegram API (429)",
                )

            # 4xx client errors (e.g. invalid chat ID, bad token) -> FAILED
            if 400 <= resp.status_code < 500:
                return TelegramDeliveryReceipt(
                    message_id=None,
                    status="FAILED",
                    error=f"Telegram API rejected request ({resp.status_code}): {resp.text[:100]}",
                )

            # 5xx server errors -> RETRYING
            return TelegramDeliveryReceipt(
                message_id=None,
                status="RETRYING",
                error=f"Telegram server error ({resp.status_code})",
            )
        except Exception as ex:
            logger.error(f"Telegram network error: {ex}")
            return TelegramDeliveryReceipt(
                message_id=None,
                status="RETRYING",
                error=f"Network error: {str(ex)}",
            )

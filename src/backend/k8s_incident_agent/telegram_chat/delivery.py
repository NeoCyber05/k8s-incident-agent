"""Translate ordered assistant events into an operator-friendly Telegram timeline."""

from __future__ import annotations

import time
from typing import Any, Protocol

from k8s_incident_agent.agent.chat.schemas import ChatEventEnvelope
from k8s_incident_agent.notifications.telegram import TelegramClient, TelegramDeliveryReceipt
from k8s_incident_agent.telegram_chat.formatting import TELEGRAM_TEXT_LIMIT, telegram_html_chunks

_TOOL_NAMES = {
    "query_prometheus_metric": "Prometheus metrics",
    "query_loki_logs": "Loki logs",
    "search_runbooks": "Kho runbook",
    "inspect_lab_runs": "Phiên mô phỏng",
}


class ToolMessageRepository(Protocol):
    async def save_tool_message(
        self, update_id: int, tool_call_id: str, telegram_message_id: str
    ) -> None: ...

    async def get_tool_message(self, update_id: int, tool_call_id: str) -> str | None: ...


class TelegramDeliveryError(RuntimeError):
    def __init__(self, message: str, *, retriable: bool, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retriable = retriable
        self.retry_after = retry_after


def split_telegram_text(text: str, limit: int = TELEGRAM_TEXT_LIMIT) -> list[str]:
    if not text:
        return []
    chunks: list[str] = []
    remaining = text
    while len(remaining) > limit:
        candidate = remaining[:limit]
        boundary = candidate.rfind("\n\n")
        include = 2
        if boundary < limit // 2:
            boundary = candidate.rfind("\n")
            include = 1
        if boundary < limit // 2:
            boundary = candidate.rfind(" ")
            include = 1
        if boundary < limit // 2:
            boundary = limit
            include = 0
        end = boundary + include
        chunks.append(remaining[:end])
        remaining = remaining[end:]
    if remaining:
        chunks.append(remaining)
    return chunks


def _tool_name(name: str) -> str:
    return _TOOL_NAMES.get(name, name.replace("_", " "))


def _require_delivery(receipt: TelegramDeliveryReceipt) -> str:
    if receipt.status == "SENT" and receipt.message_id:
        return receipt.message_id
    raise TelegramDeliveryError(
        receipt.error or "Telegram delivery failed",
        retriable=receipt.status == "RETRYING",
        retry_after=receipt.retry_after,
    )


class TelegramTimelineDelivery:
    def __init__(
        self,
        client: TelegramClient,
        repository: ToolMessageRepository,
        *,
        chat_id: int,
        update_id: int,
        edit_interval_seconds: float = 0.8,
    ) -> None:
        self.client = client
        self.repository = repository
        self.chat_id = str(chat_id)
        self.update_id = update_id
        self.edit_interval_seconds = edit_interval_seconds
        self.answer_message_id: str | None = None
        self.answer = ""
        self.last_edit_at = 0.0
        self._finalized_answer = ""

    async def consume(self, event: ChatEventEnvelope) -> None:
        payload = event.payload
        if event.type == "agent_message":
            content = str(payload.get("content", "")).strip()
            if content:
                text = f"Phân tích\n{content}"
                timeline_key = f"__agent__:{event.sequence}"
                existing = await self.repository.get_tool_message(
                    self.update_id, timeline_key
                )
                if existing:
                    _require_delivery(
                        await self.client.edit_message(self.chat_id, existing, text)
                    )
                else:
                    message_id = _require_delivery(
                        await self.client.send_message(self.chat_id, text)
                    )
                    await self.repository.save_tool_message(
                        self.update_id, timeline_key, message_id
                    )
        elif event.type == "tool_started":
            await self._tool_started(payload)
        elif event.type == "tool_completed":
            await self._tool_completed(payload)
        elif event.type == "answer_started":
            if self.answer_message_id is None:
                placeholder = "Đang tổng hợp kết quả…"
                existing = await self.repository.get_tool_message(
                    self.update_id, "__answer__"
                )
                if existing:
                    self.answer_message_id = existing
                    _require_delivery(
                        await self.client.edit_message(self.chat_id, existing, placeholder)
                    )
                else:
                    self.answer_message_id = _require_delivery(
                        await self.client.send_message(self.chat_id, placeholder)
                    )
                    await self.repository.save_tool_message(
                        self.update_id, "__answer__", self.answer_message_id
                    )
        elif event.type == "answer_delta":
            self.answer += str(payload.get("content", ""))
            if time.monotonic() - self.last_edit_at >= self.edit_interval_seconds:
                await self._edit_answer_preview()
        elif event.type == "error":
            await self._deliver_error()
        elif event.type == "run_completed":
            await self.flush()

    async def _tool_started(self, payload: dict[str, Any]) -> None:
        tool_call_id = str(payload.get("tool_call_id", ""))
        name = _tool_name(str(payload.get("name", "công cụ")))
        text = f"Công cụ sử dụng\n{name}\nTrạng thái: Đang chạy"
        existing_message_id = await self.repository.get_tool_message(
            self.update_id, tool_call_id
        )
        if existing_message_id:
            _require_delivery(
                await self.client.edit_message(self.chat_id, existing_message_id, text)
            )
            return
        message_id = _require_delivery(await self.client.send_message(self.chat_id, text))
        await self.repository.save_tool_message(self.update_id, tool_call_id, message_id)

    async def _tool_completed(self, payload: dict[str, Any]) -> None:
        tool_call_id = str(payload.get("tool_call_id", ""))
        message_id = await self.repository.get_tool_message(self.update_id, tool_call_id)
        if not message_id:
            raise TelegramDeliveryError(
                "Missing Telegram tool timeline message", retriable=True
            )
        name = _tool_name(str(payload.get("name", "công cụ")))
        status = str(payload.get("status", "error"))
        status_text = {
            "success": "Hoàn tất",
            "empty": "Không có dữ liệu",
        }.get(status, "Không thành công")
        duration = payload.get("duration_ms")
        duration_text = f" · {duration} ms" if duration is not None else ""
        text = f"Công cụ sử dụng\n{name}\nTrạng thái: {status_text}{duration_text}"
        _require_delivery(await self.client.edit_message(self.chat_id, message_id, text))

    async def _edit_answer_preview(self) -> None:
        if self.answer_message_id is None or not self.answer:
            return
        chunks = telegram_html_chunks(self.answer)
        if not chunks:
            return
        preview = chunks[0]
        _require_delivery(
            await self.client.edit_message(self.chat_id, self.answer_message_id, preview, parse_mode="HTML")
        )
        self.last_edit_at = time.monotonic()

    async def _deliver_error(self) -> None:
        text = "Không thể hoàn tất yêu cầu lúc này. Vui lòng thử lại sau."
        if self.answer_message_id:
            _require_delivery(await self.client.edit_message(self.chat_id, self.answer_message_id, text))
        else:
            self.answer_message_id = _require_delivery(await self.client.send_message(self.chat_id, text))

    async def flush(self) -> None:
        if not self.answer or self.answer == self._finalized_answer:
            return
        if self.answer_message_id is None:
            self.answer_message_id = _require_delivery(
                await self.client.send_message(self.chat_id, "Đang tổng hợp kết quả…")
            )
        chunks = telegram_html_chunks(self.answer)
        if not chunks:
            return
        _require_delivery(
            await self.client.edit_message(self.chat_id, self.answer_message_id, chunks[0], parse_mode="HTML")
        )
        for chunk in chunks[1:]:
            _require_delivery(await self.client.send_message(self.chat_id, chunk, parse_mode="HTML"))
        self._finalized_answer = self.answer

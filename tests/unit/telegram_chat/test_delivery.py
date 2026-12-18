import json
from datetime import datetime, timezone
from uuid import uuid4

import httpx
import pytest

from k8s_incident_agent.agent.chat.schemas import ChatEventEnvelope
from k8s_incident_agent.notifications.telegram import TelegramClient, TelegramDeliveryReceipt
from k8s_incident_agent.telegram_chat.commands import (
    TELEGRAM_COMMANDS,
    matches_target_callback,
    target_callback_token,
)
from k8s_incident_agent.telegram_chat.delivery import TelegramTimelineDelivery, split_telegram_text


class FakeTelegramClient:
    def __init__(self):
        self.sent: list[dict] = []
        self.edited: list[dict] = []

    async def send_message(self, chat_id: str, text: str, **kwargs) -> TelegramDeliveryReceipt:
        message_id = str(len(self.sent) + 1)
        self.sent.append({"chat_id": chat_id, "text": text, "message_id": message_id, **kwargs})
        return TelegramDeliveryReceipt(message_id=message_id, status="SENT")

    async def edit_message(self, chat_id: str, message_id: str, text: str, **kwargs) -> TelegramDeliveryReceipt:
        self.edited.append({"chat_id": chat_id, "message_id": message_id, "text": text, **kwargs})
        return TelegramDeliveryReceipt(message_id=message_id, status="SENT")


class FakeToolMessages:
    def __init__(self):
        self.values: dict[tuple[int, str], str] = {}

    async def save_tool_message(self, update_id: int, tool_call_id: str, telegram_message_id: str):
        self.values[(update_id, tool_call_id)] = telegram_message_id

    async def get_tool_message(self, update_id: int, tool_call_id: str):
        return self.values.get((update_id, tool_call_id))


def event(sequence: int, event_type: str, payload: dict) -> ChatEventEnvelope:
    return ChatEventEnvelope(
        run_id=uuid4(),
        sequence=sequence,
        timestamp=datetime.now(timezone.utc),
        type=event_type,
        payload=payload,
    )


@pytest.mark.asyncio
async def test_timeline_sends_narration_then_tool_and_edits_same_tool_message():
    client = FakeTelegramClient()
    repository = FakeToolMessages()
    delivery = TelegramTimelineDelivery(client, repository, chat_id=2001, update_id=501)

    await delivery.consume(event(1, "agent_message", {"content": "Tôi sẽ kiểm tra metrics."}))
    await delivery.consume(
        event(
            2,
            "tool_started",
            {"tool_call_id": "call-1", "name": "query_prometheus_metric", "arguments": {}},
        )
    )
    await delivery.consume(
        event(
            3,
            "tool_completed",
            {
                "tool_call_id": "call-1",
                "name": "query_prometheus_metric",
                "status": "success",
                "summary": "Metric query completed",
                "duration_ms": 21.6,
            },
        )
    )

    assert [message["text"].splitlines()[0] for message in client.sent] == [
        "Phân tích",
        "Công cụ sử dụng",
    ]
    assert client.edited[0]["message_id"] == client.sent[1]["message_id"]
    assert "Hoàn tất" in client.edited[0]["text"]
    assert "21.6 ms" in client.edited[0]["text"]


@pytest.mark.asyncio
async def test_replayed_tool_start_reuses_persisted_timeline_message():
    client = FakeTelegramClient()
    repository = FakeToolMessages()
    first = TelegramTimelineDelivery(client, repository, chat_id=2001, update_id=501)
    replay = TelegramTimelineDelivery(client, repository, chat_id=2001, update_id=501)
    started = event(
        1,
        "tool_started",
        {"tool_call_id": "call-1", "name": "query_prometheus_metric", "arguments": {}},
    )

    await first.consume(started)
    await replay.consume(started)

    assert len(client.sent) == 1
    assert client.edited[-1]["message_id"] == client.sent[0]["message_id"]


@pytest.mark.asyncio
async def test_replayed_narration_and_answer_start_reuse_timeline_messages():
    client = FakeTelegramClient()
    repository = FakeToolMessages()
    first = TelegramTimelineDelivery(client, repository, chat_id=2001, update_id=501)
    replay = TelegramTimelineDelivery(client, repository, chat_id=2001, update_id=501)
    narration = event(1, "agent_message", {"content": "Tôi sẽ kiểm tra metrics."})
    answer_started = event(2, "answer_started", {})

    await first.consume(narration)
    await first.consume(answer_started)
    await replay.consume(narration)
    await replay.consume(answer_started)

    assert len(client.sent) == 2
    assert [item["message_id"] for item in client.edited] == ["1", "2"]


@pytest.mark.asyncio
async def test_empty_tool_result_is_reported_as_no_data_not_as_failure():
    client = FakeTelegramClient()
    repository = FakeToolMessages()
    delivery = TelegramTimelineDelivery(client, repository, chat_id=2001, update_id=501)
    await delivery.consume(
        event(
            1,
            "tool_started",
            {"tool_call_id": "call-1", "name": "query_prometheus_metric", "arguments": {}},
        )
    )
    await delivery.consume(
        event(
            2,
            "tool_completed",
            {
                "tool_call_id": "call-1",
                "name": "query_prometheus_metric",
                "status": "empty",
                "duration_ms": 8.4,
            },
        )
    )

    assert "Trạng thái: Không có dữ liệu · 8.4 ms" in client.edited[-1]["text"]


@pytest.mark.asyncio
async def test_answer_is_edited_in_place_without_conclusion_label():
    client = FakeTelegramClient()
    delivery = TelegramTimelineDelivery(
        client,
        FakeToolMessages(),
        chat_id=2001,
        update_id=501,
        edit_interval_seconds=0,
    )

    await delivery.consume(event(1, "answer_started", {}))
    await delivery.consume(event(2, "answer_delta", {"content": "Hệ thống "}))
    await delivery.consume(event(3, "answer_delta", {"content": "đang ổn định."}))
    await delivery.flush()

    assert len(client.sent) == 1
    assert client.edited[-1]["text"] == "Hệ thống đang ổn định."
    assert "Kết luận" not in client.edited[-1]["text"]


@pytest.mark.asyncio
async def test_long_answer_is_split_without_exceeding_telegram_limit():
    client = FakeTelegramClient()
    delivery = TelegramTimelineDelivery(client, FakeToolMessages(), chat_id=2001, update_id=501)
    long_answer = "A" * 3000 + "\n\n" + "B" * 3000

    await delivery.consume(event(1, "answer_started", {}))
    await delivery.consume(event(2, "answer_delta", {"content": long_answer}))
    await delivery.flush()

    delivered = [client.edited[-1]["text"], *[item["text"] for item in client.sent[1:]]]
    assert "".join(delivered) == long_answer
    assert all(len(item) <= 4096 for item in delivered)


@pytest.mark.asyncio
async def test_streamed_answer_and_final_answer_use_telegram_html():
    client = FakeTelegramClient()
    delivery = TelegramTimelineDelivery(client, FakeToolMessages(), chat_id=2001, update_id=501, edit_interval_seconds=0)
    await delivery.consume(event(1, "answer_started", {}))
    await delivery.consume(event(2, "answer_delta", {"content": "### Hiện trạng\n**Nguồn:** `power < 1`"}))
    assert client.edited[-1]["parse_mode"] == "HTML"
    await delivery.flush()
    assert client.edited[-1]["text"] == "<b>Hiện trạng</b>\n\n<b>Nguồn:</b> <code>power &lt; 1</code>"
    assert client.edited[-1]["parse_mode"] == "HTML"


def test_split_telegram_text_prefers_paragraph_boundary():
    chunks = split_telegram_text("A" * 3000 + "\n\n" + "B" * 3000)
    assert chunks == ["A" * 3000 + "\n\n", "B" * 3000]


@pytest.mark.asyncio
async def test_client_sends_and_edits_using_bot_api_payloads():
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        message_id = 77
        return httpx.Response(200, json={"ok": True, "result": {"message_id": message_id}})

    client = TelegramClient(
        bot_token="secret-token",
        base_url="https://telegram.test",
        transport=httpx.MockTransport(handler),
    )
    sent = await client.send_message("2001", "hello")
    edited = await client.edit_message("2001", "77", "updated")

    assert sent.message_id == "77"
    assert edited.status == "SENT"
    assert [request.url.path for request in requests] == [
        "/botsecret-token/sendMessage",
        "/botsecret-token/editMessageText",
    ]
    assert b'"message_id":77' in requests[1].content


@pytest.mark.asyncio
async def test_client_registers_webhook_with_secret_and_message_updates_only():
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"ok": True, "result": True})

    client = TelegramClient(
        bot_token="secret-token",
        base_url="https://telegram.test",
        transport=httpx.MockTransport(handler),
    )
    await client.set_webhook("https://ops.example/api/v1/telegram/webhook", "hook_secret")

    assert requests[0].url.path.endswith("/setWebhook")
    assert requests[0].content == (
        b'{"url":"https://ops.example/api/v1/telegram/webhook",'
        b'"secret_token":"hook_secret","allowed_updates":["message","callback_query"],'
        b'"drop_pending_updates":false}'
    )


@pytest.mark.asyncio
async def test_client_exposes_retry_after_and_accepts_noop_edit():
    responses = iter(
        [
            httpx.Response(
                429,
                json={
                    "ok": False,
                    "description": "Too Many Requests",
                    "parameters": {"retry_after": 7},
                },
            ),
            httpx.Response(
                400,
                json={"ok": False, "description": "Bad Request: message is not modified"},
            ),
        ]
    )
    client = TelegramClient(
        bot_token="secret-token",
        base_url="https://telegram.test",
        transport=httpx.MockTransport(lambda request: next(responses)),
    )

    rate_limited = await client.send_message("2001", "hello")
    noop_edit = await client.edit_message("2001", "77", "same")

    assert rate_limited.status == "RETRYING"
    assert rate_limited.retry_after == 7
    assert noop_edit.status == "SENT"


@pytest.mark.asyncio
async def test_client_registers_scoped_vietnamese_commands():
    requests = []
    client = TelegramClient(
        bot_token="secret-token",
        base_url="https://telegram.test",
        transport=httpx.MockTransport(lambda request: (
            requests.append(request) or httpx.Response(200, json={"ok": True, "result": True})
        )),
    )
    await client.set_my_commands(
        list(TELEGRAM_COMMANDS),
        scope={"type": "chat", "chat_id": 2001},
        language_code="vi",
    )
    assert requests[0].url.path.endswith("/setMyCommands")
    assert json.loads(requests[0].content)["scope"] == {"type": "chat", "chat_id": 2001}
    assert json.loads(requests[0].content)["language_code"] == "vi"
    assert json.loads(requests[0].content)["commands"] == list(TELEGRAM_COMMANDS)


@pytest.mark.asyncio
async def test_client_registers_default_commands_without_language_filter():
    requests = []
    client = TelegramClient(
        bot_token="secret-token",
        base_url="https://telegram.test",
        transport=httpx.MockTransport(lambda request: (
            requests.append(request) or httpx.Response(200, json={"ok": True, "result": True})
        )),
    )

    await client.set_my_commands(
        list(TELEGRAM_COMMANDS),
        scope={"type": "chat", "chat_id": 2001},
    )

    payload = json.loads(requests[0].content)
    assert requests[0].url.path.endswith("/setMyCommands")
    assert payload == {
        "commands": list(TELEGRAM_COMMANDS),
        "scope": {"type": "chat", "chat_id": 2001},
    }


@pytest.mark.asyncio
async def test_client_sets_native_command_menu_button_for_private_chat():
    requests = []
    client = TelegramClient(
        bot_token="secret-token",
        base_url="https://telegram.test",
        transport=httpx.MockTransport(lambda request: (
            requests.append(request) or httpx.Response(200, json={"ok": True, "result": True})
        )),
    )

    await client.set_chat_menu_button(2001, menu_button={"type": "commands"})

    assert requests[0].url.path.endswith("/setChatMenuButton")
    assert json.loads(requests[0].content) == {
        "chat_id": 2001,
        "menu_button": {"type": "commands"},
    }


@pytest.mark.asyncio
async def test_client_edits_reply_markup():
    requests = []
    client = TelegramClient(
        bot_token="secret-token",
        base_url="https://telegram.test",
        transport=httpx.MockTransport(lambda request: (
            requests.append(request) or httpx.Response(200, json={"ok": True, "result": True})
        )),
    )
    receipt = await client.edit_message_reply_markup("2001", "77", {"inline_keyboard": []})
    assert receipt.status == "SENT"
    assert receipt.message_id == "77"
    assert requests[0].url.path.endswith("/editMessageReplyMarkup")
    assert json.loads(requests[0].content) == {
        "chat_id": "2001",
        "message_id": 77,
        "reply_markup": {"inline_keyboard": []},
    }


def test_target_callback_token_and_matching():
    token = target_callback_token("prod-cluster-01")
    assert len(token) == 16
    assert matches_target_callback("prod-cluster-01", token)
    assert not matches_target_callback("prod-cluster-02", token)


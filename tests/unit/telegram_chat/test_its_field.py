"""ITS field view in the Telegram Guided Command Center and chat routing."""

from __future__ import annotations

import pytest

from aiops_its.chat_sessions.domain import ScopeType
from aiops_its.chat_sessions.repository import SessionRepository
from aiops_its.its.topology import default_topology_path, load_topology
from aiops_its.platform_kernel.config import settings
from aiops_its.telegram_chat.command_service import TelegramCommandService
from aiops_its.telegram_chat.its_field import ItsFieldViews
from aiops_its.telegram_chat.its_presenter import its_question_for
from aiops_its.telegram_chat.menu_presenter import render_command_center
from aiops_its.telegram_chat.repository import TelegramChatRepository
from aiops_its.telegram_chat.schemas import CallbackKind, TelegramInboundUpdate, classify_callback
from aiops_its.telegram_chat.worker import TelegramChatWorker
from tests.integration.test_telegram_session_routing import FakeSessionChatService
from tests.unit.agent.test_its_tools import camera_hang, power_outage, prometheus, prometheus_down
from tests.unit.telegram_chat.test_command_service import (
    FakeTargetResolver,
    FakeTelegramClient,
    callback_labels,
    make_update,
    session_factory,  # noqa: F401 - fixture
)


@pytest.fixture
def its_on(monkeypatch):
    monkeypatch.setattr(settings, "ITS_MODULE_ENABLED", True)


def views(series=None, *, down=False):
    transport = prometheus_down() if down else prometheus(series if series is not None else camera_hang())
    return ItsFieldViews(None, topology=load_topology(default_topology_path()), transport=transport)


def callbacks(reply_markup):
    return [button["callback_data"] for row in reply_markup["inline_keyboard"] for button in row]


@pytest.mark.parametrize(
    ("data", "kind"),
    [
        ("menu:its", CallbackKind.MENU),
        ("menu:center", CallbackKind.MENU),
        ("nav:its:CAM-02", CallbackKind.ITS),
        ("nav:itsask:FIBER-NTS-01", CallbackKind.ITS),
        ("nav:its:../etc", CallbackKind.UNKNOWN),
        ("nav:its:", CallbackKind.UNKNOWN),
        ("inc:fix:12345678-1234-5678-1234-567812345678", CallbackKind.INCIDENT_QUICK),
        ("inc:advise:12345678-1234-5678-1234-567812345678", CallbackKind.INCIDENT_QUICK),
        ("inc:rca:12345678-1234-5678-1234-567812345678", CallbackKind.INCIDENT_QUICK),
        ("inc:drop:12345678-1234-5678-1234-567812345678", CallbackKind.UNKNOWN),
        ("inc:fix:not-a-uuid", CallbackKind.UNKNOWN),
    ],
)
def test_its_callbacks_are_classified(data, kind):
    assert classify_callback(data) is kind


def test_command_center_shows_its_button_only_when_enabled():
    assert "menu:its" not in callbacks(render_command_center(None, 0, 0).reply_markup)
    assert "menu:its" in callbacks(render_command_center(None, 0, 0, its_enabled=True).reply_markup)


async def test_overview_lists_sites_and_failing_nodes():
    view = await views(power_outage()).overview()

    assert "Ngã Tư Sở" in view.text and "0/12 thiết bị hoạt động" in view.text
    assert "Ngã Tư Vọng" in view.text
    # Infrastructure first: the cabinet explains its devices.
    assert view.text.index("CB-01") < view.text.index("CAM-01")
    data = callbacks(view.reply_markup)
    assert data[0] == "nav:its:CB-01"
    assert data[-2:] == ["menu:its", "menu:center"]


async def test_overview_reports_unavailable_telemetry():
    view = await views(down=True).overview()

    assert "Không đọc được telemetry" in view.text
    assert callbacks(view.reply_markup) == ["menu:its", "menu:center"]


async def test_node_view_shows_agent_verdict_and_ask_button():
    view = await views(camera_hang()).node("CAM-02")

    assert "Patient-0: <code>CAM-02</code>" in view.text
    assert "chính thiết bị này" in view.text
    assert "SW-01, CB-01, FIBER-NTS-01" in view.text
    assert "Reset cổng 2 của switch SW-01 cho CAM-02" in view.text
    assert callbacks(view.reply_markup) == ["nav:itsask:CAM-02", "menu:its"]


async def test_node_view_marks_symptoms_of_an_upstream_fault():
    view = await views(power_outage()).node("CAM-01")

    assert "Patient-0: <code>CB-01</code>" in view.text
    assert "CAM-01 chỉ là triệu chứng" in view.text
    assert "Phiếu sửa chữa cho CB-01 (power)" in view.text


async def test_node_view_rejects_unknown_nodes_and_sites():
    assert await views().node("NOPE-1") is None
    assert await views().node("nga-tu-so") is None


class StubViews:
    async def overview(self):
        from aiops_its.telegram_chat.menu_presenter import TelegramView

        return TelegramView(text="ITS overview", reply_markup={"inline_keyboard": []})

    async def node(self, node_id):
        from aiops_its.telegram_chat.menu_presenter import TelegramView

        return None if node_id == "NOPE-1" else TelegramView(text=f"node {node_id}")


async def test_its_command_and_navigation(session_factory, its_on):  # noqa: F811
    telegram = FakeTelegramClient()
    service = TelegramCommandService(session_factory, telegram, FakeTargetResolver(), its_views=StubViews())

    assert await service.handle_command(make_update(text="/its"), "/its")
    assert telegram.sent[-1]["text"] == "ITS overview"

    await service.handle_command(make_update(update_id=2, text="/menu"), "/menu")
    assert "📡 Tình trạng ITS" in callback_labels(telegram.sent[-1]["kwargs"]["reply_markup"])

    assert await service.handle_navigation(make_update(update_id=3, callback_data="nav:its:CAM-02", callback_query_id="q"))
    assert telegram.edited[-1]["text"] == "node CAM-02"

    await service.handle_navigation(make_update(update_id=4, callback_data="nav:its:NOPE-1", callback_query_id="q"))
    assert "NOPE-1" in telegram.sent[-1]["text"]


async def test_its_command_explains_disabled_module(session_factory, monkeypatch):  # noqa: F811
    monkeypatch.setattr(settings, "ITS_MODULE_ENABLED", False)
    telegram = FakeTelegramClient()
    service = TelegramCommandService(session_factory, telegram, FakeTargetResolver(), its_views=StubViews())

    await service.handle_command(make_update(text="/its"), "/its")

    assert "ITS_MODULE_ENABLED" in telegram.sent[-1]["text"]


def _worker(session_factory, telegram):  # noqa: F811
    chat = FakeSessionChatService(session_factory)
    worker = TelegramChatWorker(
        session_factory,
        session_chat_service=chat,
        telegram_client=telegram,
        target_resolver=FakeTargetResolver(),
    )
    return worker, chat


async def _enqueue(session_factory, **fields):  # noqa: F811
    async with session_factory() as session:
        await TelegramChatRepository(session).enqueue(
            TelegramInboundUpdate(chat_id=2001, user_id=3001, message_id=51, **fields)
        )


async def _scope_of(session_factory, session_id):  # noqa: F811
    async with session_factory() as session:
        return (await SessionRepository(session).get(session_id)).scope.type


async def test_field_question_without_target_runs_in_system_scope(session_factory, its_on):  # noqa: F811
    telegram = FakeTelegramClient()
    worker, chat = _worker(session_factory, telegram)
    await _enqueue(session_factory, update_id=1, text="Tại sao CAM-02 chết?")

    await worker.process_next()

    assert [run.message for run in chat.prepared_runs] == ["Tại sao CAM-02 chết?"]
    assert await _scope_of(session_factory, chat.prepared_runs[0].session.id) is ScopeType.SYSTEM


async def test_generic_question_without_target_still_asks_for_a_target(session_factory, its_on):  # noqa: F811
    telegram = FakeTelegramClient()
    worker, chat = _worker(session_factory, telegram)
    await _enqueue(session_factory, update_id=1, text="CPU của checkout thế nào?")

    await worker.process_next()

    assert chat.prepared_runs == []
    assert "/targets" in telegram.sent[-1]["text"]


async def test_ask_ai_button_runs_the_field_question(session_factory, its_on):  # noqa: F811
    telegram = FakeTelegramClient()
    worker, chat = _worker(session_factory, telegram)
    await _enqueue(session_factory, update_id=1, callback_query_id="cb-1", callback_data="nav:itsask:CAM-02")

    await worker.process_next()

    assert [run.message for run in chat.prepared_runs] == [its_question_for("CAM-02")]
    assert telegram.answered_callbacks and telegram.answered_callbacks[0]["id"] == "cb-1"

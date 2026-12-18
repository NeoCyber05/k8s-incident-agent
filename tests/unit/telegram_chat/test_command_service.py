"""Unit tests for TelegramCommandService: commands and navigation."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any
import pytest
from tests.mongo_seed import seed, fetch, flush
from k8s_incident_agent.platform_kernel.mongo import commit_unit

from k8s_incident_agent.actions.domain import (
    ActionProposalSource,
    ActionRequest,
    ActionRisk,
    ActionState,
    TargetRef,
)
from k8s_incident_agent.actions.repository import ActionRepository
from k8s_incident_agent.chat_sessions.domain import (
    ActorSource,
    BindingKind,
    ChatActor,
    IncidentStatus,
    ScopeType,
    SessionKind,
    SessionScope,
    SessionStatus,
    TitleSource,
)
from k8s_incident_agent.chat_sessions.persistence import ChatSessionModel, IncidentCaseModel
from k8s_incident_agent.chat_sessions.repository import SessionRepository
from k8s_incident_agent.notifications.telegram import TelegramDeliveryReceipt
from k8s_incident_agent.targets.models import OperationalTargetSummary
from k8s_incident_agent.targets.resolver import OperationalTargetResolver
from k8s_incident_agent.telegram_chat.action_models import TelegramActionCardModel
from k8s_incident_agent.telegram_chat.action_repository import TelegramActionCardRepository
from k8s_incident_agent.telegram_chat.commands import target_callback_token
from k8s_incident_agent.telegram_chat.persistence import TelegramChatTargetModel, TelegramChatUpdateModel
from k8s_incident_agent.telegram_chat.repository import TelegramChatRepository
from k8s_incident_agent.telegram_chat.schemas import TelegramUpdateState

# Import TelegramCommandService (will fail in Step 2 before implementation)
try:
    from k8s_incident_agent.telegram_chat.command_service import TelegramCommandService
except ImportError:
    TelegramCommandService = None  # type: ignore

UTC_NOW = datetime(2026, 9, 22, 8, 30, 0, tzinfo=timezone.utc)


class FakeTelegramClient:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []
        self.edited: list[dict[str, Any]] = []
        self.answered_callbacks: list[dict[str, Any]] = []
        self._counter = 100

    async def send_message(self, chat_id: str, text: str, *args, **kwargs) -> TelegramDeliveryReceipt:
        self._counter += 1
        msg_id = str(self._counter)
        self.sent.append({"id": msg_id, "chat_id": chat_id, "text": text, "kwargs": kwargs})
        return TelegramDeliveryReceipt(message_id=msg_id, status="SENT")

    async def edit_message(self, chat_id: str, message_id: str, text: str, *args, **kwargs) -> TelegramDeliveryReceipt:
        self.edited.append({"id": message_id, "chat_id": chat_id, "text": text, "kwargs": kwargs})
        return TelegramDeliveryReceipt(message_id=message_id, status="SENT")

    async def answer_callback_query(self, callback_query_id: str, text: str | None = None, *args, **kwargs) -> dict[str, Any]:
        self.answered_callbacks.append({"id": callback_query_id, "text": text, "kwargs": kwargs})
        return {"ok": True}


class FakeTargetResolver:
    def __init__(self, targets: list[OperationalTargetSummary] | None = None) -> None:
        self.targets = targets or [
            OperationalTargetSummary(
                target_id="hotel-reservation",
                application_id="hotel-reservation",
                namespace="hotel-res",
                observed_state="DEGRADED",
                observed_at=UTC_NOW,
            ),
            OperationalTargetSummary(
                target_id="order-service",
                application_id="order-service",
                namespace="ecommerce",
                observed_state="RUNNING",
                observed_at=UTC_NOW,
            ),
        ]

    async def list_targets(self) -> list[OperationalTargetSummary]:
        return list(self.targets)

    async def resolve(self, target_id: str) -> OperationalTargetSummary:
        for t in self.targets:
            if t.target_id == target_id:
                return t
        raise ValueError(f"Target '{target_id}' not found")


@pytest.fixture
async def session_factory(mongo_session_factory):
    factory = mongo_session_factory
    yield factory


def make_update(
    update_id: int = 1,
    chat_id: int = 2001,
    user_id: int = 3001,
    text: str | None = None,
    callback_data: str | None = None,
    callback_query_id: str | None = None,
    message_id: int = 101,
) -> TelegramChatUpdateModel:
    return TelegramChatUpdateModel(
        update_id=update_id,
        chat_id=chat_id,
        user_id=user_id,
        username="operator_bob",
        message_id=message_id,
        text=text,
        callback_data=callback_data,
        callback_query_id=callback_query_id,
        state=TelegramUpdateState.PROCESSING.value,
        created_at=UTC_NOW,
    )


def callback_labels(reply_markup: dict[str, Any] | None) -> list[str]:
    if not reply_markup or "inline_keyboard" not in reply_markup:
        return []
    return [btn["text"] for row in reply_markup["inline_keyboard"] for btn in row]


@pytest.mark.asyncio
async def test_menu_shows_current_target_incident_and_pending_counts(session_factory):
    telegram = FakeTelegramClient()
    resolver = FakeTargetResolver()
    service = TelegramCommandService(session_factory, telegram, resolver)

    # Set target for (2001, 3001)
    async with session_factory() as session:
        await TelegramChatRepository(session).set_target(2001, 3001, "hotel-reservation")

        # Create 2 active incident sessions
        now = datetime.now(timezone.utc)
        for i in range(2):
            inc_id = f"inc-{i}"
            sess_id = f"sess-inc-{i}"
            await seed(session, 
                IncidentCaseModel(
                    id=inc_id,
                    correlation_key=f"corr-{i}",
                    status=IncidentStatus.OPEN.value,
                    title=f"Sự cố {i}",
                    primary_target_id="hotel-reservation",
                    opened_at=now,
                    created_at=now,
                    updated_at=now,
                )
            )
            await seed(session, 
                ChatSessionModel(
                    id=sess_id,
                    incident_id=inc_id,
                    kind=SessionKind.INCIDENT.value,
                    status=SessionStatus.ACTIVE.value,
                    scope_type=ScopeType.TARGET.value,
                    target_id="hotel-reservation",
                    title=f"Sự cố {i}",
                    title_state="NOT_REQUIRED",
                    title_source="INCIDENT",
                    created_by_source=ActorSource.SYSTEM.value,
                    created_by_actor_id="system",
                    created_at=now,
                    updated_at=now,
                    last_activity_at=now,
                )
            )

        # Create 1 active action card for chat 2001 (awaiting approval, not expired)
        target = TargetRef(cluster="c1", namespace="ns1", resource_kind="Deployment", resource_name="w1")
        req1 = ActionRequest.create(
            action_name="restart_workload",
            action_version="1",
            arguments={},
            target=target,
            target_summary="c1/ns1/w1",
            source=ActionProposalSource.ASSISTANT_CONVERSATION,
            source_correlation_ids={"chat_id": "2001"},
            reason="test",
            expected_impact="test",
            risk=ActionRisk.LOW,
            blast_radius="test",
            planned_verification="test",
            rollback_guidance="test",
            idempotency_key="idemp-1",
            now=now,
            request_id="act-1",
        )
        req1.state = ActionState.AWAITING_APPROVAL
        req1.expires_at = now + timedelta(minutes=10)
        await ActionRepository(session).create(req1)

        # Create action card binding for chat 2001
        await seed(session, 
            TelegramActionCardModel(
                id="card-1",
                action_request_id="act-1",
                chat_id=2001,
                desired_action_lock_version=req1.lock_version,
                rendered_action_lock_version=-1,
                delivery_state="PENDING",
                available_at=now,
                created_at=now,
                updated_at=now,
            )
        )
        await flush(session)

    update = make_update(text="/menu")
    handled = await service.handle_command(update, "/menu")
    assert handled is True
    assert len(telegram.sent) == 1
    sent = telegram.sent[-1]
    assert "Trung tâm vận hành" in sent["text"]
    assert "hotel-reservation" in sent["text"]
    assert callback_labels(sent["kwargs"].get("reply_markup")) == [
        "🚨 Sự cố · 2",
        "⏳ Chờ duyệt · 1",
        "🎯 Mục tiêu",
        "🆕 Phiên mới",
    ]


@pytest.mark.asyncio
async def test_start_command_copy_reflects_auto_read_and_approval_for_changes(session_factory):
    telegram = FakeTelegramClient()
    resolver = FakeTargetResolver()
    service = TelegramCommandService(session_factory, telegram, resolver)

    update = make_update(text="/start")
    handled = await service.handle_command(update, "/start")
    assert handled is True
    assert len(telegram.sent) == 1
    sent = telegram.sent[0]
    # Verify copy no longer claims read-only only, but mentions automatic read and human approval for changes
    assert "chỉ sử dụng công cụ đọc dữ liệu" not in sent["text"]
    assert "đọc" in sent["text"].lower()
    assert "phê duyệt" in sent["text"].lower()
    assert "Trung tâm vận hành" in sent["text"]
    assert callback_labels(sent["kwargs"].get("reply_markup")) == [
        "🚨 Sự cố · 0",
        "⏳ Chờ duyệt · 0",
        "🎯 Mục tiêu",
        "🆕 Phiên mới",
    ]


@pytest.mark.asyncio
async def test_help_command_lists_all_supported_commands(session_factory):
    telegram = FakeTelegramClient()
    resolver = FakeTargetResolver()
    service = TelegramCommandService(session_factory, telegram, resolver)

    update = make_update(text="/help")
    handled = await service.handle_command(update, "/help")
    assert handled is True
    assert len(telegram.sent) == 1
    sent = telegram.sent[0]["text"]
    for cmd in ["/start", "/menu", "/targets", "/incidents", "/pending", "/new", "/help"]:
        assert cmd in sent


@pytest.mark.asyncio
async def test_targets_command_renders_targets_list(session_factory):
    telegram = FakeTelegramClient()
    resolver = FakeTargetResolver()
    service = TelegramCommandService(session_factory, telegram, resolver)

    update = make_update(text="/targets")
    handled = await service.handle_command(update, "/targets")
    assert handled is True
    assert len(telegram.sent) == 1
    sent = telegram.sent[0]
    assert "Mục tiêu vận hành" in sent["text"]
    buttons = callback_labels(sent["kwargs"].get("reply_markup"))
    assert any("hotel-reservation" in b for b in buttons)
    assert any("order-service" in b for b in buttons)


@pytest.mark.asyncio
async def test_incidents_command_renders_incident_list(session_factory):
    telegram = FakeTelegramClient()
    resolver = FakeTargetResolver()
    service = TelegramCommandService(session_factory, telegram, resolver)

    now = datetime.now(timezone.utc)
    async with session_factory() as session:
        await seed(session, 
            IncidentCaseModel(
                id="inc-99",
                correlation_key="corr-99",
                status=IncidentStatus.OPEN.value,
                title="Sự cố sập database order",
                primary_target_id="order-service",
                opened_at=now,
                created_at=now,
                updated_at=now,
            )
        )
        await seed(session, 
            ChatSessionModel(
                id="sess-inc-99",
                incident_id="inc-99",
                kind=SessionKind.INCIDENT.value,
                status=SessionStatus.ACTIVE.value,
                scope_type=ScopeType.TARGET.value,
                target_id="order-service",
                title="Sự cố sập database order",
                title_state="NOT_REQUIRED",
                title_source="INCIDENT",
                created_by_source=ActorSource.SYSTEM.value,
                created_by_actor_id="system",
                created_at=now,
                updated_at=now,
                last_activity_at=now,
            )
        )
        await flush(session)

    update = make_update(text="/incidents")
    handled = await service.handle_command(update, "/incidents")
    assert handled is True
    assert len(telegram.sent) == 1
    sent = telegram.sent[0]
    assert "Sự cố đang mở" in sent["text"]
    assert any("Sự cố sập database order" in b for b in callback_labels(sent["kwargs"].get("reply_markup")))


@pytest.mark.asyncio
async def test_pending_command_filters_expired_and_unrelated_actions(session_factory):
    telegram = FakeTelegramClient()
    resolver = FakeTargetResolver()
    service = TelegramCommandService(session_factory, telegram, resolver)

    now = datetime.now(timezone.utc)
    target = TargetRef(cluster="c1", namespace="ns1", resource_kind="Deployment", resource_name="w1")

    async with session_factory() as session:
        # Action 1: awaiting approval, not expired, for chat 2001
        req1 = ActionRequest.create(
            action_name="restart_workload",
            action_version="1",
            arguments={},
            target=target,
            target_summary="c1/ns1/w1",
            source=ActionProposalSource.ASSISTANT_CONVERSATION,
            source_correlation_ids={"chat_id": "2001"},
            reason="test 1",
            expected_impact="test",
            risk=ActionRisk.LOW,
            blast_radius="test",
            planned_verification="test",
            rollback_guidance="test",
            idempotency_key="idemp-p1",
            now=now,
            request_id="act-p1",
        )
        req1.state = ActionState.AWAITING_APPROVAL
        req1.expires_at = now + timedelta(minutes=10)
        await ActionRepository(session).create(req1)
        await seed(session, 
            TelegramActionCardModel(
                id="card-p1",
                action_request_id="act-p1",
                chat_id=2001,
                desired_action_lock_version=req1.lock_version,
                rendered_action_lock_version=-1,
                delivery_state="PENDING",
                available_at=now,
                created_at=now,
                updated_at=now,
            )
        )

        # Action 2: awaiting approval, EXPIRED, for chat 2001
        req2 = ActionRequest.create(
            action_name="scale_workload",
            action_version="1",
            arguments={},
            target=target,
            target_summary="c1/ns1/w1",
            source=ActionProposalSource.ASSISTANT_CONVERSATION,
            source_correlation_ids={"chat_id": "2001"},
            reason="test 2",
            expected_impact="test",
            risk=ActionRisk.MEDIUM,
            blast_radius="test",
            planned_verification="test",
            rollback_guidance="test",
            idempotency_key="idemp-p2",
            now=now,
            request_id="act-p2",
        )
        req2.state = ActionState.AWAITING_APPROVAL
        req2.expires_at = now - timedelta(minutes=5)
        await ActionRepository(session).create(req2)
        await seed(session, 
            TelegramActionCardModel(
                id="card-p2",
                action_request_id="act-p2",
                chat_id=2001,
                desired_action_lock_version=req2.lock_version,
                rendered_action_lock_version=-1,
                delivery_state="PENDING",
                available_at=now,
                created_at=now,
                updated_at=now,
            )
        )

        # Action 3: awaiting approval, not expired, but for chat 9999 (NOT 2001)
        req3 = ActionRequest.create(
            action_name="rollout_undo",
            action_version="1",
            arguments={},
            target=target,
            target_summary="c1/ns1/w1",
            source=ActionProposalSource.ASSISTANT_CONVERSATION,
            source_correlation_ids={"chat_id": "9999"},
            reason="test 3",
            expected_impact="test",
            risk=ActionRisk.HIGH,
            blast_radius="test",
            planned_verification="test",
            rollback_guidance="test",
            idempotency_key="idemp-p3",
            now=now,
            request_id="act-p3",
        )
        req3.state = ActionState.AWAITING_APPROVAL
        req3.expires_at = now + timedelta(minutes=10)
        await ActionRepository(session).create(req3)
        await seed(session, 
            TelegramActionCardModel(
                id="card-p3",
                action_request_id="act-p3",
                chat_id=9999,
                desired_action_lock_version=req3.lock_version,
                rendered_action_lock_version=-1,
                delivery_state="PENDING",
                available_at=now,
                created_at=now,
                updated_at=now,
            )
        )
        await flush(session)

    update = make_update(chat_id=2001, text="/pending")
    handled = await service.handle_command(update, "/pending")
    assert handled is True
    assert len(telegram.sent) == 1
    sent = telegram.sent[0]
    assert "Hành động chờ duyệt" in sent["text"]
    # Only act-p1 should be in the list
    assert "restart_workload" in sent["text"]
    assert "scale_workload" not in sent["text"]
    assert "rollout_undo" not in sent["text"]


@pytest.mark.asyncio
async def test_new_and_reset_commands(session_factory):
    telegram = FakeTelegramClient()
    resolver = FakeTargetResolver()
    service = TelegramCommandService(session_factory, telegram, resolver)

    async with session_factory() as session:
        await TelegramChatRepository(session).set_target(2001, 3001, "hotel-reservation")

    # 1. /new
    update_new = make_update(text="/new")
    handled = await service.handle_command(update_new, "/new")
    assert handled is True
    assert "khởi tạo phiên hội thoại mới" in telegram.sent[-1]["text"].lower()

    async with session_factory() as session:
        adhoc_id = await TelegramChatRepository(session).get_adhoc_session(2001, 3001)
        assert adhoc_id is not None
        sess = await SessionRepository(session).get(adhoc_id)
        assert sess is not None
        assert sess.status == SessionStatus.ACTIVE
        assert sess.scope.target_id == "hotel-reservation"

    # 2. /reset
    update_reset = make_update(text="/reset")
    handled = await service.handle_command(update_reset, "/reset")
    assert handled is True
    assert "làm mới" in telegram.sent[-1]["text"].lower()

    async with session_factory() as session:
        new_adhoc_id = await TelegramChatRepository(session).get_adhoc_session(2001, 3001)
        assert new_adhoc_id != adhoc_id
        old_sess = await SessionRepository(session).get(adhoc_id)
        assert old_sess.status == SessionStatus.ARCHIVED


@pytest.mark.asyncio
async def test_target_command_resolves_and_updates_target(session_factory):
    telegram = FakeTelegramClient()
    resolver = FakeTargetResolver()
    service = TelegramCommandService(session_factory, telegram, resolver)

    update = make_update(text="/target hotel-reservation")
    handled = await service.handle_command(update, "/target")
    assert handled is True
    assert "Đã chọn target vận hành: hotel-reservation" in telegram.sent[-1]["text"]

    async with session_factory() as session:
        target = await TelegramChatRepository(session).get_target(2001, 3001)
        assert target == "hotel-reservation"


@pytest.mark.asyncio
async def test_navigation_target_callback_resolves_hash_and_creates_session(session_factory):
    telegram = FakeTelegramClient()
    resolver = FakeTargetResolver()
    service = TelegramCommandService(session_factory, telegram, resolver)

    target = resolver.targets[0]
    token = target_callback_token(target.target_id)
    update = make_update(callback_data=f"nav:target:{token}", callback_query_id="cq-1")

    handled = await service.handle_navigation(update)
    assert handled is True
    assert any("Đã chọn target vận hành: hotel-reservation" in s["text"] for s in telegram.sent)

    async with session_factory() as session:
        saved_target = await TelegramChatRepository(session).get_target(2001, 3001)
        assert saved_target == "hotel-reservation"
        adhoc_id = await TelegramChatRepository(session).get_adhoc_session(2001, 3001)
        assert adhoc_id is not None


@pytest.mark.asyncio
async def test_navigation_menu_callbacks(session_factory):
    telegram = FakeTelegramClient()
    resolver = FakeTargetResolver()
    service = TelegramCommandService(session_factory, telegram, resolver)

    # 1. menu:targets
    update_t = make_update(callback_data="menu:targets", callback_query_id="cq-t")
    assert await service.handle_navigation(update_t) is True
    assert "Mục tiêu vận hành" in (telegram.sent[-1]["text"] if telegram.sent else telegram.edited[-1]["text"])

    # 2. menu:incidents
    update_i = make_update(callback_data="menu:incidents", callback_query_id="cq-i")
    assert await service.handle_navigation(update_i) is True

    # 3. menu:pending
    update_p = make_update(callback_data="menu:pending", callback_query_id="cq-p")
    assert await service.handle_navigation(update_p) is True

    # 4. menu:new
    update_n = make_update(callback_data="menu:new", callback_query_id="cq-n")
    assert await service.handle_navigation(update_n) is True


@pytest.mark.asyncio
async def test_navigation_incident_callback_connects_to_discussion(session_factory):
    telegram = FakeTelegramClient()
    resolver = FakeTargetResolver()
    service = TelegramCommandService(session_factory, telegram, resolver)

    now = datetime.now(timezone.utc)
    sess_id = "sess-inc-demo"
    async with session_factory() as session:
        await seed(session, 
            IncidentCaseModel(
                id="inc-demo",
                correlation_key="corr-demo",
                status=IncidentStatus.OPEN.value,
                title="Sự cố mạng diện rộng",
                primary_target_id="order-service",
                opened_at=now,
                created_at=now,
                updated_at=now,
            )
        )
        await seed(session, 
            ChatSessionModel(
                id=sess_id,
                incident_id="inc-demo",
                kind=SessionKind.INCIDENT.value,
                status=SessionStatus.ACTIVE.value,
                scope_type=ScopeType.TARGET.value,
                target_id="order-service",
                title="Sự cố mạng diện rộng",
                title_state="NOT_REQUIRED",
                title_source="INCIDENT",
                created_by_source=ActorSource.SYSTEM.value,
                created_by_actor_id="system",
                created_at=now,
                updated_at=now,
                last_activity_at=now,
            )
        )
        await flush(session)

    update = make_update(callback_data=f"nav:incident:{sess_id}", callback_query_id="cq-inc")
    handled = await service.handle_navigation(update)
    assert handled is True
    card = (telegram.sent or telegram.edited)[-1]
    assert "Sự cố mạng diện rộng" in card["text"]
    buttons = [b["callback_data"] for row in card["kwargs"]["reply_markup"]["inline_keyboard"] for b in row]
    assert f"inc:fix:{sess_id}" in buttons
    assert f"discuss:{sess_id}" in buttons
    async with session_factory() as session:
        assert await SessionRepository(session).is_session_bound_to_chat(sess_id, str(update.chat_id))


@pytest.mark.asyncio
async def test_navigation_action_callback_renders_card(session_factory):
    telegram = FakeTelegramClient()
    resolver = FakeTargetResolver()
    service = TelegramCommandService(session_factory, telegram, resolver)

    now = datetime.now(timezone.utc)
    target = TargetRef(cluster="c1", namespace="ns1", resource_kind="Deployment", resource_name="w1")

    async with session_factory() as session:
        req = ActionRequest.create(
            action_name="restart_workload",
            action_version="1",
            arguments={},
            target=target,
            target_summary="c1/ns1/w1",
            source=ActionProposalSource.ASSISTANT_CONVERSATION,
            source_correlation_ids={"chat_id": "2001"},
            reason="test card",
            expected_impact="test",
            risk=ActionRisk.LOW,
            blast_radius="test",
            planned_verification="test",
            rollback_guidance="test",
            idempotency_key="idemp-c1",
            now=now,
            request_id="act-card-1",
        )
        req.state = ActionState.AWAITING_APPROVAL
        await ActionRepository(session).create(req)
        await flush(session)

    update = make_update(callback_data="nav:action:act-card-1", callback_query_id="cq-act")
    handled = await service.handle_navigation(update)
    assert handled is True
    assert len(telegram.sent) == 1
    sent = telegram.sent[-1]
    assert "Khởi động lại workload" in sent["text"] or "restart_workload" in sent["text"]
    # The pending view must let the operator decide, not just read.
    assert any(
        b["callback_data"].startswith("ac:")
        for row in sent["kwargs"]["reply_markup"]["inline_keyboard"]
        for b in row
    )
    assert "Tiếp tục duyệt" in str(sent["kwargs"]["reply_markup"])
    async with session_factory() as session:
        card = await TelegramActionCardRepository(session).get_for_action_chat("act-card-1", update.chat_id)
    assert card is not None and card.message_id == int(sent["id"])
    assert card.delivery_state == "DELIVERED"


class FlakyTelegramClient(FakeTelegramClient):
    async def send_message(self, chat_id: str, text: str, *args, **kwargs) -> TelegramDeliveryReceipt:
        return TelegramDeliveryReceipt(message_id=None, status="RETRYING", error="Network error: ")


@pytest.mark.asyncio
async def test_failed_command_delivery_raises_so_worker_retries(session_factory):
    from k8s_incident_agent.telegram_chat.delivery import TelegramDeliveryError

    service = TelegramCommandService(session_factory, FlakyTelegramClient(), FakeTargetResolver())
    update = make_update(text="/help")
    async with session_factory() as session:
        await seed(session, update)
        await flush(session)

    with pytest.raises(TelegramDeliveryError) as raised:
        await service.handle_command(update, "/help")

    assert raised.value.retriable is True
    async with session_factory() as session:
        stored = await fetch(session, TelegramChatUpdateModel, update.update_id)
    assert stored.state != TelegramUpdateState.COMPLETED.value

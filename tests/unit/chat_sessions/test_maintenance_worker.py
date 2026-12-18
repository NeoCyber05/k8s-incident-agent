from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from tests.mongo_seed import seed, fetch, flush
from k8s_incident_agent.platform_kernel.mongo import commit_unit

from k8s_incident_agent.alerts.domain import AlertStatus
from k8s_incident_agent.alerts.persistence import AlertRecordModel
from k8s_incident_agent.chat_sessions.domain import (
    ActorSource,
    IncidentStatus,
    MessageRole,
    ScopeType,
    SessionKind,
    SessionScope,
    SessionStatus,
    TitleSource,
    TitleState,
)
from k8s_incident_agent.chat_sessions.persistence import (
    ChatMessageModel,
    ChatSessionModel,
    IncidentAlertModel,
    IncidentCaseModel,
)
from k8s_incident_agent.chat_sessions.repository import SessionRepository
from k8s_incident_agent.chat_sessions.worker import (
    ChatSessionMaintenanceWorker,
    fallback_title,
)
import k8s_incident_agent.chat_sessions.worker as worker_module
from k8s_incident_agent.llm.contracts import LlmExecutionSnapshot, ResolvedLlm
from k8s_incident_agent.llm.runtime import LlmConnection
from k8s_incident_agent.detection.smart.persistence import SmartMonitorStateModel

SMART_IDENTITY = dict(
    source_id="its-sim",
    segment="simulator",
    environment="production",
    application_id="its",
    monitor_id="cabinet-temp-anomaly",
    entity_id="CB-01",
)


def _smart_alert(now, **overrides):
    labels = {"detector": "smart", **SMART_IDENTITY}
    defaults = dict(
        id=str(uuid4()),
        fingerprint=f"fp-smart-{uuid4().hex[:8]}",
        alert_name="SmartAnomaly",
        service="its",
        environment="production",
        status=AlertStatus.RESOLVED.value,
        severity="warning",
        labels=labels,
        annotations={},
        starts_at=now - timedelta(minutes=30),
        received_at=now - timedelta(minutes=30),
        last_seen_at=now,
        content_hash=f"hash-{uuid4().hex[:8]}",
    )
    defaults.update(overrides)
    return AlertRecordModel(**defaults)


def _smart_monitor_state(now, **overrides):
    defaults = dict(
        id=str(uuid4()),
        **SMART_IDENTITY,
        mode="alert",
        phase="normal",
        anomalous_streak=0,
        normal_streak=5,
        last_evaluated_at=now.timestamp(),
        phase_changed_at=now.timestamp(),
        revision=3,
        disposed=False,
        next_snapshot_sequence=1,
    )
    defaults.update(overrides)
    return SmartMonitorStateModel(**defaults)


class FakeTitleProvider:
    def __init__(self, title: str = "Tóm tắt sự cố", should_fail: bool = False):
        self.title = title
        self.should_fail = should_fail
        self.calls: list[tuple[str, str]] = []

    async def generate(self, first_user: str, first_answer: str) -> str:
        self.calls.append((first_user, first_answer))
        if self.should_fail:
            raise RuntimeError("LLM provider error")
        return self.title


@pytest.fixture
async def session_factory(mongo_session_factory):
    factory = mongo_session_factory
    yield factory


def test_fallback_title_logic():
    assert fallback_title("") == "Hội thoại mới"
    assert fallback_title("   ") == "Hội thoại mới"
    assert fallback_title("Kiểm tra hệ thống đặt phòng") == "Kiểm tra hệ thống đặt phòng"
    long_prompt = "A" * 100
    res = fallback_title(long_prompt)
    assert len(res) == 80
    assert res.endswith("…")


@pytest.mark.asyncio
async def test_maintenance_worker_closes_due_incident_and_session(session_factory):
    now = datetime(2026, 9, 15, 12, 0, tzinfo=timezone.utc)

    async with session_factory() as session:
        # 1. Due incident for closure (resolved, grace period expired)
        inc1 = IncidentCaseModel(
            id=str(uuid4()),
            correlation_key="corr-1",
            status=IncidentStatus.RECOVERY_PENDING.value,
            title="Sự cố 1 đã hồi phục",
            close_after=now - timedelta(seconds=10),
            opened_at=now - timedelta(minutes=30),
            created_at=now - timedelta(minutes=30),
            updated_at=now - timedelta(minutes=10),
        )
        await seed(session, inc1)
        sess1 = ChatSessionModel(
            id=str(uuid4()),
            incident_id=inc1.id,
            kind=SessionKind.INCIDENT.value,
            status=SessionStatus.ACTIVE.value,
            scope_type=ScopeType.TARGET.value,
            target_id="hotel-reservation",
            title="Sự cố 1 đã hồi phục",
            created_by_source=ActorSource.SYSTEM.value,
            created_by_actor_id="system",
            created_at=now - timedelta(minutes=30),
            updated_at=now - timedelta(minutes=10),
        )
        await seed(session, sess1)

        # 2. Incident not yet due (grace period not expired)
        inc2 = IncidentCaseModel(
            id=str(uuid4()),
            correlation_key="corr-2",
            status=IncidentStatus.RECOVERY_PENDING.value,
            title="Sự cố 2 đang chờ",
            close_after=now + timedelta(seconds=300),
            opened_at=now - timedelta(minutes=10),
            created_at=now - timedelta(minutes=10),
            updated_at=now,
        )
        await seed(session, inc2)
        sess2 = ChatSessionModel(
            id=str(uuid4()),
            incident_id=inc2.id,
            kind=SessionKind.INCIDENT.value,
            status=SessionStatus.ACTIVE.value,
            scope_type=ScopeType.TARGET.value,
            target_id="hotel-reservation",
            title="Sự cố 2 đang chờ",
            created_by_source=ActorSource.SYSTEM.value,
            created_by_actor_id="system",
            created_at=now - timedelta(minutes=10),
            updated_at=now,
        )
        await seed(session, sess2)

        # 3. Due incident but linked alert is FIRING again
        inc3 = IncidentCaseModel(
            id=str(uuid4()),
            correlation_key="corr-3",
            status=IncidentStatus.RECOVERY_PENDING.value,
            title="Sự cố 3 bắn lại cảnh báo",
            close_after=now - timedelta(seconds=10),
            opened_at=now - timedelta(minutes=20),
            created_at=now - timedelta(minutes=20),
            updated_at=now - timedelta(minutes=10),
        )
        await seed(session, inc3)
        alert3 = AlertRecordModel(
            id=str(uuid4()),
            fingerprint="fp-3",
            alert_name="CPU Spike",
            service="booking",
            environment="production",
            status=AlertStatus.FIRING.value,
            severity="critical",
            labels={},
            annotations={},
            starts_at=now - timedelta(minutes=20),
            received_at=now - timedelta(minutes=20),
            last_seen_at=now,
            content_hash="hash3",
        )
        await seed(session, alert3)
        await seed(session, 
            IncidentAlertModel(
                incident_id=inc3.id,
                alert_id=alert3.id,
                fingerprint=alert3.fingerprint,
                alert_version=1,
                correlation_rule="fingerprint",
                attached_at=now - timedelta(minutes=20),
                last_seen_at=now,
            )
        )
        await flush(session)

    worker = ChatSessionMaintenanceWorker(
        session_factory=session_factory,
        now_fn=lambda: now,
    )
    result = await worker.process_once()

    assert result.closed == 1

    async with session_factory() as session:
        rechecked_inc1 = await fetch(session, IncidentCaseModel, inc1.id)
        rechecked_sess1 = await fetch(session, ChatSessionModel, sess1.id)
        rechecked_inc2 = await fetch(session, IncidentCaseModel, inc2.id)
        rechecked_inc3 = await fetch(session, IncidentCaseModel, inc3.id)

        # Incident 1 closed atomically with session 1
        assert rechecked_inc1.status == IncidentStatus.CLOSED.value
        assert rechecked_inc1.closed_at is not None
        assert rechecked_sess1.status == SessionStatus.CLOSED.value

        # Incident 2 remains RECOVERY_PENDING
        assert rechecked_inc2.status == IncidentStatus.RECOVERY_PENDING.value

        # Incident 3 was reopened to OPEN because linked alert is FIRING
        assert rechecked_inc3.status == IncidentStatus.OPEN.value
        assert rechecked_inc3.close_after is None


@pytest.mark.asyncio
async def test_maintenance_worker_archives_due_adhoc_sessions(session_factory):
    now = datetime(2026, 9, 15, 12, 0, tzinfo=timezone.utc)

    async with session_factory() as session:
        # Ad-hoc session due for archiving
        sess_due = ChatSessionModel(
            id=str(uuid4()),
            kind=SessionKind.ADHOC.value,
            status=SessionStatus.ACTIVE.value,
            scope_type=ScopeType.SYSTEM.value,
            title="Phiên cũ",
            archive_after=now - timedelta(hours=1),
            created_by_source=ActorSource.WEB.value,
            created_by_actor_id="web-operator",
            created_at=now - timedelta(days=2),
            updated_at=now - timedelta(days=1),
        )
        await seed(session, sess_due)

        # Ad-hoc session not due
        sess_recent = ChatSessionModel(
            id=str(uuid4()),
            kind=SessionKind.ADHOC.value,
            status=SessionStatus.ACTIVE.value,
            scope_type=ScopeType.SYSTEM.value,
            title="Phiên mới",
            archive_after=now + timedelta(hours=20),
            created_by_source=ActorSource.WEB.value,
            created_by_actor_id="web-operator",
            created_at=now - timedelta(hours=4),
            updated_at=now - timedelta(hours=4),
        )
        await seed(session, sess_recent)
        await flush(session)

    worker = ChatSessionMaintenanceWorker(
        session_factory=session_factory,
        now_fn=lambda: now,
    )
    result = await worker.process_once()

    assert result.archived == 1

    async with session_factory() as session:
        r_due = await fetch(session, ChatSessionModel, sess_due.id)
        r_recent = await fetch(session, ChatSessionModel, sess_recent.id)
        assert r_due.status == SessionStatus.ARCHIVED.value
        assert r_recent.status == SessionStatus.ACTIVE.value


@pytest.mark.asyncio
async def test_maintenance_worker_generates_titles_for_pending_sessions(session_factory):
    now = datetime(2026, 9, 15, 12, 0, tzinfo=timezone.utc)
    sess_id = str(uuid4())

    async with session_factory() as session:
        sess = ChatSessionModel(
            id=sess_id,
            kind=SessionKind.ADHOC.value,
            status=SessionStatus.ACTIVE.value,
            scope_type=ScopeType.SYSTEM.value,
            title="Hội thoại mới",
            title_state=TitleState.PENDING.value,
            title_available_at=now - timedelta(seconds=5),
            created_by_source=ActorSource.WEB.value,
            created_by_actor_id="web-operator",
            created_at=now - timedelta(minutes=5),
            updated_at=now - timedelta(minutes=5),
        )
        await seed(session, sess)
        await seed(session, 
            ChatMessageModel(
                id=str(uuid4()),
                session_id=sess_id,
                role=MessageRole.USER.value,
                actor_source=ActorSource.WEB.value,
                actor_id="web-operator",
                content="Kiểm tra hệ thống Kubernetes cluster",
                created_at=now - timedelta(minutes=5),
            )
        )
        await seed(session, 
            ChatMessageModel(
                id=str(uuid4()),
                session_id=sess_id,
                role=MessageRole.ASSISTANT.value,
                actor_source=ActorSource.AGENT.value,
                actor_id="assistant",
                content="Cluster có 3 node đang hoạt động bình thường.",
                created_at=now - timedelta(minutes=4),
            )
        )
        await flush(session)

    provider = FakeTitleProvider(title="Kiểm tra Kubernetes Cluster")
    worker = ChatSessionMaintenanceWorker(
        session_factory=session_factory,
        title_provider=provider,
        now_fn=lambda: now,
    )
    result = await worker.process_once()

    assert result.titled == 1
    assert len(provider.calls) == 1
    assert provider.calls[0][0] == "Kiểm tra hệ thống Kubernetes cluster"

    async with session_factory() as session:
        updated_sess = await fetch(session, ChatSessionModel, sess_id)
        assert updated_sess.title == "Kiểm tra Kubernetes Cluster"
        assert updated_sess.title_state == TitleState.READY.value
        assert updated_sess.title_source == TitleSource.LLM.value


@pytest.mark.asyncio
async def test_maintenance_worker_retries_and_falls_back_after_max_attempts(session_factory):
    now = datetime(2026, 9, 15, 12, 0, tzinfo=timezone.utc)
    sess_id = str(uuid4())

    async with session_factory() as session:
        sess = ChatSessionModel(
            id=sess_id,
            kind=SessionKind.ADHOC.value,
            status=SessionStatus.ACTIVE.value,
            scope_type=ScopeType.SYSTEM.value,
            title="Hội thoại mới",
            title_state=TitleState.PENDING.value,
            title_attempt=0,
            title_available_at=now,
            created_by_source=ActorSource.WEB.value,
            created_by_actor_id="web-operator",
            created_at=now,
            updated_at=now,
        )
        await seed(session, sess)
        await seed(session, 
            ChatMessageModel(
                id=str(uuid4()),
                session_id=sess_id,
                role=MessageRole.USER.value,
                actor_source=ActorSource.WEB.value,
                actor_id="web-operator",
                content="Một câu hỏi dài về CPU usage của service A",
                created_at=now,
            )
        )
        await flush(session)

    provider = FakeTitleProvider(should_fail=True)
    worker = ChatSessionMaintenanceWorker(
        session_factory=session_factory,
        title_provider=provider,
        max_title_attempts=3,
        title_retry_seconds=30,
        now_fn=lambda: now,
    )

    # Pass 1 -> RETRYING (attempt 1)
    await worker.process_once()
    async with session_factory() as session:
        s1 = await fetch(session, ChatSessionModel, sess_id)
        assert s1.title_state == TitleState.RETRYING.value
        assert s1.title_attempt == 1

    # Pass 2 -> advance time to after title_available_at
    now2 = now + timedelta(seconds=35)
    worker.now_fn = lambda: now2
    await worker.process_once()
    async with session_factory() as session:
        s2 = await fetch(session, ChatSessionModel, sess_id)
        assert s2.title_state == TitleState.RETRYING.value
        assert s2.title_attempt == 2

    # Pass 3 -> reaches max_attempts (3) -> FAILED + fallback title
    now3 = now2 + timedelta(seconds=35)
    worker.now_fn = lambda: now3
    await worker.process_once()
    async with session_factory() as session:
        s3 = await fetch(session, ChatSessionModel, sess_id)
        assert s3.title_state == TitleState.FAILED.value
        assert s3.title_attempt == 3
        assert s3.title == "Một câu hỏi dài về CPU usage của service A"
        assert s3.title_source == TitleSource.FALLBACK.value


@pytest.mark.asyncio
async def test_default_title_provider_uses_assistant_binding_and_persists_execution(monkeypatch, session_factory):
    now = datetime(2026, 10, 11, 12, 0, tzinfo=timezone.utc)
    session_id = str(uuid4())
    async with session_factory() as session:
        await seed(session, ChatSessionModel(
            id=session_id, kind=SessionKind.ADHOC.value, status=SessionStatus.ACTIVE.value,
            scope_type=ScopeType.SYSTEM.value, title="Hội thoại mới", title_state=TitleState.PENDING.value,
            title_attempt=0, title_available_at=now, created_by_source=ActorSource.WEB.value,
            created_by_actor_id="web-operator", created_at=now, updated_at=now,
        ))
        await seed(session, ChatMessageModel(
            id=str(uuid4()), session_id=session_id, role=MessageRole.USER.value,
            actor_source=ActorSource.WEB.value, actor_id="web-operator", content="Kiểm tra checkout",
            created_at=now,
        ))
        await seed(session, ChatMessageModel(
            id=str(uuid4()), session_id=session_id, role=MessageRole.ASSISTANT.value,
            actor_source=ActorSource.AGENT.value, actor_id="assistant", content="Đang kiểm tra.",
            created_at=now + timedelta(seconds=1),
        ))
        await flush(session)

    snapshot = LlmExecutionSnapshot(
        purpose="assistant", connection_id=str(uuid4()), connection_name="Gemini assistant",
        provider="gemini", requested_model="gemini-title", selection_source="purpose",
        connection_revision=2, binding_revision=3, resolved_at=now,
    )
    resolved = ResolvedLlm(
        LlmConnection("gemini", "gemini-title", "title-secret", None, 30, "database"), snapshot,
    )
    resolved_purposes: list[str] = []

    async def fake_resolve(purpose, *, db):
        resolved_purposes.append(purpose)
        return resolved

    async def completion(**kwargs):
        assert kwargs["model"] == "gemini/gemini-title"
        assert kwargs["api_key"] == "title-secret"
        return SimpleNamespace(
            model="gemini/gemini-title",
            choices=[SimpleNamespace(message=SimpleNamespace(content="Checkout · kiểm tra lỗi"))],
        )

    import litellm
    monkeypatch.setattr(worker_module, "resolve_llm_for_purpose", fake_resolve)
    monkeypatch.setattr(litellm, "acompletion", completion)
    worker = ChatSessionMaintenanceWorker(session_factory, now_fn=lambda: now)

    result = await worker.process_once()

    assert result.titled == 1
    assert resolved_purposes == ["assistant"]
    async with session_factory() as session:
        saved = await fetch(session, ChatSessionModel, session_id)
        assert saved.title == "Checkout · kiểm tra lỗi"
        assert saved.llm_title_execution["purpose"] == "assistant"
        assert saved.llm_title_execution["requested_model"] == "gemini-title"
        assert saved.llm_title_execution["invocation_status"] == "responded"


async def _seed_smart_incident(session_factory, now, *, monitor_state_kwargs=None):
    inc_id = str(uuid4())
    async with session_factory() as session:
        inc = IncidentCaseModel(
            id=inc_id,
            correlation_key="corr-smart",
            status=IncidentStatus.RECOVERY_PENDING.value,
            title="Sự cố smart-alert",
            close_after=now - timedelta(seconds=10),
            opened_at=now - timedelta(minutes=30),
            created_at=now - timedelta(minutes=30),
            updated_at=now - timedelta(minutes=10),
        )
        await seed(session, inc)
        alert = _smart_alert(now)
        await seed(session, alert)
        await seed(session, 
            IncidentAlertModel(
                incident_id=inc_id,
                alert_id=alert.id,
                fingerprint=alert.fingerprint,
                alert_version=1,
                correlation_rule="fingerprint",
                attached_at=now - timedelta(minutes=30),
                resolved_at=now - timedelta(minutes=15),
                last_seen_at=now,
            )
        )
        if monitor_state_kwargs is not None:
            await seed(session, _smart_monitor_state(now, **monitor_state_kwargs))
        await flush(session)
    return inc_id


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "monitor_state_kwargs",
    [
        None,  # missing monitor state entirely
        {"phase": "firing", "normal_streak": 0},
        {"phase": "pending", "normal_streak": 0},
        {"phase": "normal", "normal_streak": 2},  # not enough consecutive normals
        {"phase": "normal", "normal_streak": 5, "disposed": True},
    ],
)
async def test_smart_incident_stays_recovery_pending_without_proof(session_factory, monitor_state_kwargs):
    now = datetime(2026, 9, 15, 12, 0, tzinfo=timezone.utc)
    inc_id = await _seed_smart_incident(session_factory, now, monitor_state_kwargs=monitor_state_kwargs)

    worker = ChatSessionMaintenanceWorker(session_factory=session_factory, now_fn=lambda: now)
    result = await worker.process_once()

    assert result.closed == 0
    async with session_factory() as session:
        rechecked = await fetch(session, IncidentCaseModel, inc_id)
        assert rechecked.status == IncidentStatus.RECOVERY_PENDING.value
        # closure attempt deferred, claim released (not held)
        assert rechecked.claim_token is None
        assert rechecked.close_after.replace(tzinfo=timezone.utc) > now


@pytest.mark.asyncio
async def test_smart_incident_stays_recovery_pending_when_state_stale(session_factory):
    now = datetime(2026, 9, 15, 12, 0, tzinfo=timezone.utc)
    stale_eval = (now - timedelta(hours=1)).timestamp()
    inc_id = await _seed_smart_incident(
        session_factory,
        now,
        monitor_state_kwargs={"phase": "normal", "normal_streak": 5, "last_evaluated_at": stale_eval},
    )

    worker = ChatSessionMaintenanceWorker(session_factory=session_factory, now_fn=lambda: now)
    result = await worker.process_once()

    assert result.closed == 0
    async with session_factory() as session:
        rechecked = await fetch(session, IncidentCaseModel, inc_id)
        assert rechecked.status == IncidentStatus.RECOVERY_PENDING.value


@pytest.mark.asyncio
async def test_smart_incident_closes_with_five_fresh_normal_samples(session_factory):
    now = datetime(2026, 9, 15, 12, 0, tzinfo=timezone.utc)
    inc_id = await _seed_smart_incident(
        session_factory,
        now,
        monitor_state_kwargs={
            "phase": "normal",
            "normal_streak": 5,
            "last_evaluated_at": now.timestamp(),
        },
    )

    worker = ChatSessionMaintenanceWorker(session_factory=session_factory, now_fn=lambda: now)
    result = await worker.process_once()

    assert result.closed == 1
    async with session_factory() as session:
        rechecked = await fetch(session, IncidentCaseModel, inc_id)
        assert rechecked.status == IncidentStatus.CLOSED.value
        assert rechecked.closed_at is not None


@pytest.mark.asyncio
async def test_deferred_smart_incident_does_not_busy_loop(session_factory):
    """A deferred closure must not be immediately re-claimable within the same tick."""
    now = datetime(2026, 9, 15, 12, 0, tzinfo=timezone.utc)
    inc_id = await _seed_smart_incident(
        session_factory, now, monitor_state_kwargs={"phase": "firing", "normal_streak": 0}
    )

    worker = ChatSessionMaintenanceWorker(session_factory=session_factory, now_fn=lambda: now)
    # process_once's own claim loop already runs until claim_due_incident_closures
    # returns nothing -- if deferral didn't release+push close_after forward,
    # this single process_once call would spin forever reclaiming inc_id.
    result = await worker.process_once()
    assert result.closed == 0

    async with session_factory() as session:
        rechecked = await fetch(session, IncidentCaseModel, inc_id)
        assert rechecked.status == IncidentStatus.RECOVERY_PENDING.value
        assert rechecked.close_after is not None
        assert rechecked.close_after.replace(tzinfo=timezone.utc) > now

    # Immediately re-running at the same "now" must not reclaim it (close_after is in the future).
    result2 = await worker.process_once()
    assert result2.closed == 0


@pytest.mark.asyncio
async def test_non_smart_incident_closure_unaffected_by_smart_gate(session_factory):
    """Generic incidents (no detector:smart alert) must keep prior closure behavior unchanged."""
    now = datetime(2026, 9, 15, 12, 0, tzinfo=timezone.utc)
    inc_id = str(uuid4())
    async with session_factory() as session:
        inc = IncidentCaseModel(
            id=inc_id,
            correlation_key="corr-generic",
            status=IncidentStatus.RECOVERY_PENDING.value,
            title="Sự cố thường",
            close_after=now - timedelta(seconds=10),
            opened_at=now - timedelta(minutes=30),
            created_at=now - timedelta(minutes=30),
            updated_at=now - timedelta(minutes=10),
        )
        await seed(session, inc)
        alert = AlertRecordModel(
            id=str(uuid4()),
            fingerprint="fp-generic",
            alert_name="DiskFull",
            service="booking",
            environment="production",
            status=AlertStatus.RESOLVED.value,
            severity="critical",
            labels={},
            annotations={},
            starts_at=now - timedelta(minutes=30),
            received_at=now - timedelta(minutes=30),
            last_seen_at=now,
            content_hash="hash-generic",
        )
        await seed(session, alert)
        await seed(session, 
            IncidentAlertModel(
                incident_id=inc_id,
                alert_id=alert.id,
                fingerprint=alert.fingerprint,
                alert_version=1,
                correlation_rule="fingerprint",
                attached_at=now - timedelta(minutes=30),
                resolved_at=now - timedelta(minutes=15),
                last_seen_at=now,
            )
        )
        await flush(session)

    worker = ChatSessionMaintenanceWorker(session_factory=session_factory, now_fn=lambda: now)
    result = await worker.process_once()

    assert result.closed == 1
    async with session_factory() as session:
        rechecked = await fetch(session, IncidentCaseModel, inc_id)
        assert rechecked.status == IncidentStatus.CLOSED.value

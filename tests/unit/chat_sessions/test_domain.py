"""Unit tests for chat sessions domain models, lifecycle, and invariants."""

from datetime import datetime, timedelta, timezone
import pytest

from k8s_incident_agent.chat_sessions.domain import (
    ActorSource,
    BindingKind,
    ChatActor,
    ChatChannelBinding,
    ChatMessage,
    ChatRun,
    ChatRunClaim,
    ChatRunState,
    ChatSession,
    ChatSessionEvent,
    IncidentAlert,
    IncidentCase,
    IncidentStatus,
    MessageRole,
    ScopeType,
    SessionKind,
    SessionScope,
    SessionStatus,
    TitleSource,
    TitleState,
)
from k8s_incident_agent.chat_sessions.persistence import ChatSessionModel

NOW = datetime(2026, 9, 14, 10, 0, tzinfo=timezone.utc)


def test_incident_recovery_grace_reopens_then_closes():
    """Kiểm tra quy trình recovery grace của IncidentCase: OPEN -> RECOVERY_PENDING -> OPEN -> CLOSED."""
    incident = IncidentCase.open("fingerprint:hotel:fp-1", "Hotel latency", "hotel-reservation", NOW)
    assert incident.status is IncidentStatus.OPEN
    assert incident.close_after is None

    incident.begin_recovery(NOW, grace_seconds=600)
    assert incident.status is IncidentStatus.RECOVERY_PENDING
    assert incident.close_after == NOW + timedelta(seconds=600)

    incident.reopen(NOW + timedelta(seconds=120))
    assert incident.status is IncidentStatus.OPEN
    assert incident.close_after is None
    assert incident.recovery_started_at is None

    incident.begin_recovery(NOW + timedelta(seconds=300), grace_seconds=600)
    incident.close(NOW + timedelta(seconds=900))
    assert incident.status is IncidentStatus.CLOSED
    assert incident.closed_at == NOW + timedelta(seconds=900)
    assert incident.close_after is None


def test_closed_incident_and_session_are_not_writable():
    """Kiểm tra bất biến: Incident và Session khi đã CLOSED thì cấm mọi thao tác ghi / phục hồi."""
    incident = IncidentCase.open("fingerprint:hotel:fp-1", "Hotel latency", "hotel-reservation", NOW)
    incident.begin_recovery(NOW, grace_seconds=600)
    incident.close(NOW + timedelta(seconds=600))

    with pytest.raises(ValueError, match="closed incident"):
        incident.reopen(NOW + timedelta(seconds=601))

    with pytest.raises(ValueError, match="closed incident"):
        incident.begin_recovery(NOW + timedelta(seconds=601))

    session = ChatSession.for_incident(incident.id, "Hotel latency", NOW)
    session.close(NOW)

    with pytest.raises(ValueError, match="closed session"):
        session.touch(NOW + timedelta(seconds=1))

    with pytest.raises(ValueError, match="closed session"):
        session.archive(NOW + timedelta(seconds=1))

    with pytest.raises(ValueError, match="closed session"):
        session.activate(NOW + timedelta(seconds=1))

    with pytest.raises(ValueError, match="closed session"):
        session.update_scope(SessionScope(type=ScopeType.SYSTEM), NOW + timedelta(seconds=1))


def test_adhoc_defaults_to_system_scope_and_reactivates():
    """Kiểm tra lifecycle của Ad-hoc session: tạo mới mặc định SYSTEM, lưu trữ sau 24h và kích hoạt lại."""
    session = ChatSession.new_adhoc("web-operator", NOW)
    assert session.kind is SessionKind.ADHOC
    assert session.scope == SessionScope(type=ScopeType.SYSTEM)
    assert session.archive_after == NOW + timedelta(hours=24)
    assert session.status is SessionStatus.ACTIVE

    session.archive(NOW + timedelta(hours=24))
    assert session.status is SessionStatus.ARCHIVED

    session.activate(NOW + timedelta(hours=25))
    assert session.status is SessionStatus.ACTIVE
    assert session.archive_after == NOW + timedelta(hours=49)


def test_incident_session_properties_and_invariants():
    """Kiểm tra các bất biến đặc thù của INCIDENT session (không được archive, scope không được sửa thủ công)."""
    session = ChatSession.for_incident("inc-123", "Hotel latency", NOW, primary_target_id="hotel-reservation")
    assert session.kind is SessionKind.INCIDENT
    assert session.incident_id == "inc-123"
    assert session.scope == SessionScope(type=ScopeType.TARGET, target_id="hotel-reservation")
    assert session.archive_after is None
    assert session.title_source is TitleSource.INCIDENT
    assert session.title_state is TitleState.NOT_REQUIRED

    with pytest.raises(ValueError, match="incident sessions cannot be archived"):
        session.archive(NOW)

    with pytest.raises(ValueError, match="incident session scope is derived"):
        session.update_scope(SessionScope(type=ScopeType.SYSTEM), NOW)


def test_session_scope_validation_rules():
    """Kiểm tra validation invariants chặt chẽ của Value Object SessionScope."""
    # SYSTEM không được có pinned identifiers
    with pytest.raises(ValueError, match="SYSTEM scope cannot contain pinned identifiers"):
        SessionScope(type=ScopeType.SYSTEM, target_id="hotel-reservation")
    with pytest.raises(ValueError, match="SYSTEM scope cannot contain pinned identifiers"):
        SessionScope(type=ScopeType.SYSTEM, suite_id="s1")

    # TARGET bắt buộc có target_id
    with pytest.raises(ValueError, match="TARGET scope requires target_id"):
        SessionScope(type=ScopeType.TARGET, target_id=None)
    with pytest.raises(ValueError, match="TARGET scope requires target_id"):
        SessionScope(type=ScopeType.TARGET, target_id="")

    # LAB_SCENARIO bắt buộc có cả suite_id và scenario_id
    with pytest.raises(ValueError, match="LAB_SCENARIO scope requires suite_id and scenario_id"):
        SessionScope(type=ScopeType.LAB_SCENARIO, suite_id="s1", scenario_id=None)
    with pytest.raises(ValueError, match="LAB_SCENARIO scope requires suite_id and scenario_id"):
        SessionScope(type=ScopeType.LAB_SCENARIO, suite_id=None, scenario_id="sc1")

    # Hợp lệ
    valid_sys = SessionScope(type=ScopeType.SYSTEM)
    assert valid_sys.target_id is None

    valid_target = SessionScope(type=ScopeType.TARGET, target_id="hotel-reservation")
    assert valid_target.target_id == "hotel-reservation"

    valid_lab = SessionScope(type=ScopeType.LAB_SCENARIO, suite_id="aiopslab", scenario_id="cpu_hog", lab_run_id="run-1")
    assert valid_lab.lab_run_id == "run-1"


def test_chat_actor_validation():
    """Kiểm tra validation của ChatActor Value Object."""
    actor = ChatActor(source=ActorSource.WEB, actor_id="web-operator", display_name="Operator")
    assert actor.source is ActorSource.WEB
    assert actor.actor_id == "web-operator"

    with pytest.raises(ValueError, match="actor_id cannot be empty"):
        ChatActor(source=ActorSource.WEB, actor_id="")


def test_chat_run_lifecycle_and_expiration():
    """Kiểm tra lifecycle, lease timeout và state transitions của ChatRun."""
    run = ChatRun(
        id="run-1",
        session_id="session-1",
        input_message_id="msg-1",
        state=ChatRunState.RUNNING,
        started_at=NOW,
        lease_expires_at=NOW + timedelta(seconds=300),
        claim_token="claim-token-123",
        claimed_by="worker-1",
    )
    assert not run.is_expired(NOW + timedelta(seconds=299))
    assert run.is_expired(NOW + timedelta(seconds=300))
    assert run.is_expired(NOW + timedelta(seconds=301))

    run.complete(NOW + timedelta(seconds=50))
    assert run.state is ChatRunState.COMPLETED
    assert run.completed_at == NOW + timedelta(seconds=50)

    # Failed run
    failed_run = ChatRun(
        id="run-2",
        session_id="session-1",
        input_message_id="msg-2",
        state=ChatRunState.RUNNING,
        started_at=NOW,
        lease_expires_at=NOW + timedelta(seconds=300),
        claim_token="token-2",
        claimed_by="worker-1",
    )
    failed_run.fail("CONTEXT_FAILED", NOW + timedelta(seconds=10))
    assert failed_run.state is ChatRunState.FAILED
    assert failed_run.error_code == "CONTEXT_FAILED"

    # Cancelled run
    cancelled_run = ChatRun(
        id="run-3",
        session_id="session-1",
        input_message_id="msg-3",
        state=ChatRunState.RUNNING,
        started_at=NOW,
        lease_expires_at=NOW + timedelta(seconds=300),
        claim_token="token-3",
        claimed_by="worker-1",
    )
    cancelled_run.cancel(NOW + timedelta(seconds=15))
    assert cancelled_run.state is ChatRunState.CANCELLED


def test_chat_session_sequence_allocation():
    """Kiểm tra sequence allocation tăng đơn điệu từ 1 cho audit event trail."""
    session = ChatSession.new_adhoc("web-operator", NOW)
    assert session.next_event_sequence == 1
    assert session.allocate_next_sequence() == 1
    assert session.next_event_sequence == 2
    assert session.allocate_next_sequence() == 2
    assert session.next_event_sequence == 3


def test_incident_alert_lifecycle():
    """Kiểm tra lifecycle của IncidentAlert liên kết giữa IncidentCase và AlertRecord."""
    link = IncidentAlert(
        incident_id="inc-1",
        alert_id="alert-1",
        fingerprint_snapshot="fp-1",
        alert_version_snapshot=1,
        correlation_rule="fingerprint",
        attached_at=NOW,
        resolved_at=None,
        last_seen_at=NOW,
    )
    assert link.resolved_at is None
    assert link.fingerprint == "fp-1"
    assert link.alert_version == 1

    link.mark_resolved(NOW + timedelta(seconds=60))
    assert link.resolved_at == NOW + timedelta(seconds=60)
    assert link.last_seen_at == NOW + timedelta(seconds=60)

    link.touch(NOW + timedelta(seconds=120), version=2)
    assert link.resolved_at is None
    assert link.alert_version_snapshot == 2
    assert link.last_seen_at == NOW + timedelta(seconds=120)


def test_adhoc_session_scope_update():
    """Kiểm tra thay đổi scope của ad-hoc session khi còn active."""
    session = ChatSession.new_adhoc("web-operator", NOW)
    assert session.scope.type is ScopeType.SYSTEM

    new_scope = SessionScope(type=ScopeType.TARGET, target_id="social-network")
    session.update_scope(new_scope, NOW + timedelta(minutes=5))
    assert session.scope == new_scope
    assert session.last_activity_at == NOW + timedelta(minutes=5)
    assert session.archive_after == NOW + timedelta(minutes=5) + timedelta(hours=24)


def test_chat_message_and_event_actor_properties():
    """Kiểm tra các thuộc tính actor và claim của ChatMessage, ChatSessionEvent, ChatRunClaim."""
    msg = ChatMessage(
        id="msg-1",
        session_id="session-1",
        role=MessageRole.USER,
        actor_source=ActorSource.WEB,
        actor_id="operator-1",
        actor_display_name="Operator 1",
        content="Xin chào hệ thống",
        created_at=NOW,
    )
    assert msg.actor.source == ActorSource.WEB
    assert msg.actor.actor_id == "operator-1"
    assert msg.actor.display_name == "Operator 1"

    event = ChatSessionEvent(
        id="evt-1",
        session_id="session-1",
        sequence=1,
        event_type="user_message",
        payload={"text": "Xin chào hệ thống"},
        created_at=NOW,
        actor_source=ActorSource.WEB,
        actor_id="operator-1",
    )
    assert event.actor is not None
    assert event.actor.actor_id == "operator-1"

    run = ChatRun(
        id="run-1",
        session_id="session-1",
        input_message_id="msg-1",
        state=ChatRunState.RUNNING,
        started_at=NOW,
        lease_expires_at=NOW + timedelta(seconds=300),
        claim_token="token-1",
        claimed_by="worker-1",
    )
    claim = ChatRunClaim(run=run)
    assert claim.run.id == "run-1"


def test_chat_channel_binding_properties():
    """Kiểm tra thuộc tính của ChatChannelBinding."""
    binding = ChatChannelBinding(
        id="bind-1",
        session_id="session-1",
        channel="TELEGRAM",
        external_chat_id="chat-999",
        external_message_id="msg-888",
        binding_kind=BindingKind.ALERT_NOTIFICATION,
        created_at=NOW,
        notification_thread_id="thread-777",
    )
    assert binding.kind == BindingKind.ALERT_NOTIFICATION
    assert binding.channel == "TELEGRAM"
    assert binding.external_chat_id == "chat-999"


def test_chat_session_persistence_roundtrip_preserves_operator_activity_and_closed_at():
    """Kiểm tra chuyển đổi đối ngẫu (roundtrip) from_domain() -> to_domain()
    bảo toàn nguyên vẹn has_operator_activity và closed_at không bị mất dữ liệu.
    """
    # 1. Kịch bản mặc định: Ad-hoc session mới tạo, chưa có hoạt động operator và chưa đóng
    session_default = ChatSession.new_adhoc("web-operator", NOW)
    assert session_default.has_operator_activity is False
    assert session_default.closed_at is None

    model_default = ChatSessionModel.from_domain(session_default)
    assert model_default.has_operator_activity is False
    assert model_default.closed_at is None

    reloaded_default = model_default.to_domain()
    assert reloaded_default.has_operator_activity is False
    assert reloaded_default.closed_at is None
    assert reloaded_default.id == session_default.id
    assert reloaded_default.status is session_default.status

    # 2. Kịch bản Incident session: có operator activity và sau đó được đóng
    session_incident = ChatSession.for_incident(
        "inc-123", "Hotel Latency Incident", NOW, primary_target_id="hotel-reservation"
    )
    activity_time = NOW + timedelta(minutes=5)
    session_incident.record_operator_activity(activity_time)
    assert session_incident.has_operator_activity is True

    close_time = NOW + timedelta(minutes=20)
    session_incident.close(close_time)
    assert session_incident.status is SessionStatus.CLOSED
    assert session_incident.closed_at == close_time

    model_incident = ChatSessionModel.from_domain(session_incident)
    assert model_incident.has_operator_activity is True
    assert model_incident.closed_at == close_time

    reloaded_incident = model_incident.to_domain()
    assert reloaded_incident.has_operator_activity is True
    assert reloaded_incident.closed_at == close_time
    assert reloaded_incident.status is SessionStatus.CLOSED
    assert reloaded_incident.id == session_incident.id
    assert reloaded_incident.incident_id == "inc-123"
    assert reloaded_incident.scope == session_incident.scope
    assert reloaded_incident.title == "Hotel Latency Incident"

    # 3. Kịch bản Ad-hoc session có operator activity nhưng chưa đóng
    session_adhoc_active = ChatSession.new_adhoc("web-operator", NOW)
    session_adhoc_active.record_operator_activity(NOW + timedelta(minutes=2))
    assert session_adhoc_active.has_operator_activity is True
    assert session_adhoc_active.closed_at is None

    reloaded_adhoc = ChatSessionModel.from_domain(session_adhoc_active).to_domain()
    assert reloaded_adhoc.has_operator_activity is True
    assert reloaded_adhoc.closed_at is None


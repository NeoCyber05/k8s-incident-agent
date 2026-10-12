from datetime import datetime, timezone

from aiops_its.chat_sessions.domain import ActorSource, ChatRun, ChatRunState, ChatSession, SessionScope, ScopeType
from aiops_its.chat_sessions.persistence import ChatRunModel, ChatSessionModel
from aiops_its.llm.models import LlmBindingModel, LlmConnectionModel
from aiops_its.rca.domain import RcaRun, RcaState
from aiops_its.rca.persistence import RcaRunModel


def _execution():
    return {
        "purpose": "assistant",
        "connection_id": "f4f794b6-701e-4e91-8e33-92a6022e4f58",
        "connection_name": "Gemini",
        "provider": "gemini",
        "requested_model": "gemini-2.5-flash",
        "response_models": [],
        "selection_source": "session",
        "connection_revision": 3,
        "binding_revision": 0,
        "session_revision": 1,
        "resolved_at": datetime.now(timezone.utc).isoformat(),
        "invocation_status": "attempted",
    }


def test_llm_profile_and_binding_models_match_migration_contract():
    assert set(LlmConnectionModel.__table__.columns.keys()) >= {
        "id", "name", "provider", "base_url", "model", "timeout_seconds",
        "encrypted_api_key", "api_key_hint", "enabled", "revision", "last_test", "model_catalog",
    }
    assert set(LlmBindingModel.__table__.columns.keys()) >= {
        "purpose", "connection_id", "model", "revision", "updated_at",
    }


def test_chat_session_and_run_roundtrip_execution_selection_metadata():
    now = datetime.now(timezone.utc)
    session = ChatSession.new_adhoc("operator", now, scope=SessionScope(type=ScopeType.SYSTEM))
    session.llm_selection = {"connection_id": "f4f794b6-701e-4e91-8e33-92a6022e4f58", "model": "gemini-2.5-flash"}
    session.llm_selection_revision = 1
    session.llm_title_execution = _execution()

    restored_session = ChatSessionModel.from_domain(session).to_domain()

    assert restored_session.llm_selection == session.llm_selection
    assert restored_session.llm_selection_revision == 1
    assert restored_session.llm_title_execution == session.llm_title_execution

    run = ChatRun(
        id="run-1", session_id=session.id, input_message_id=None, state=ChatRunState.RUNNING,
        started_at=now, lease_expires_at=now, claim_token="claim", claimed_by="worker",
        llm_execution=_execution(),
    )
    restored_run = ChatRunModel.from_domain(run).to_domain()
    assert restored_run.llm_execution == run.llm_execution


def test_rca_run_roundtrip_execution_metadata():
    run = RcaRun(id="rca-1", alert_id="alert-1", analysis_version=1, state=RcaState.ANALYZING)
    run.llm_execution = _execution() | {"purpose": "rca", "selection_source": "purpose"}

    restored = RcaRunModel(id=run.id, alert_id=run.alert_id, analysis_version=1, state=run.state.value,
                           llm_execution=run.llm_execution).to_domain()

    assert restored.llm_execution == run.llm_execution
    assert RcaRunModel.__table__.c.model.type.length == 256

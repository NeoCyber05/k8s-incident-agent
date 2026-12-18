"""Pydantic schemas and DTOs for the Chat Sessions API."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal
from pydantic import BaseModel, ConfigDict, Field

from k8s_incident_agent.chat_sessions.domain import (
    ChatMessage,
    ChatSession,
    ChatSessionEvent,
    ScopeType,
    SessionScope,
)
from k8s_incident_agent.llm.contracts import LlmSelection


class SystemScopeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["SYSTEM"]


class TargetScopeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["TARGET"]
    target_id: str = Field(min_length=1, max_length=128)


class LabScenarioScopeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["LAB_SCENARIO"]
    suite_id: str = Field(min_length=1, max_length=128)
    scenario_id: str = Field(min_length=1, max_length=128)
    lab_run_id: str | None = Field(default=None, max_length=64)


SessionScopeBody = Annotated[
    SystemScopeBody | TargetScopeBody | LabScenarioScopeBody,
    Field(discriminator="type"),
]


def scope_body_to_domain(body: SessionScopeBody) -> SessionScope:
    if body.type == "SYSTEM":
        return SessionScope(type=ScopeType.SYSTEM)
    if body.type == "TARGET":
        return SessionScope(type=ScopeType.TARGET, target_id=body.target_id)
    if body.type == "LAB_SCENARIO":
        return SessionScope(
            type=ScopeType.LAB_SCENARIO,
            suite_id=body.suite_id,
            scenario_id=body.scenario_id,
            lab_run_id=body.lab_run_id,
        )
    raise ValueError(f"Unknown scope type: {body.type}")


class CreateSessionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scope: SessionScopeBody
    llm_selection: LlmSelection | None = None


class UpdateSessionModelBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    selection: LlmSelection | None
    expected_revision: int = Field(ge=0)


class UpdateScopeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scope: SessionScopeBody


class SessionRunBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    message: str = Field(min_length=1)


class ScopeResponse(BaseModel):
    type: str
    target_id: str | None = None
    suite_id: str | None = None
    scenario_id: str | None = None
    lab_run_id: str | None = None


class SessionResponse(BaseModel):
    id: str
    kind: str
    status: str
    title: str
    title_source: str
    scope: ScopeResponse
    incident_id: str | None = None
    created_by_source: str
    created_by_actor_id: str
    has_operator_activity: bool
    last_activity_at: datetime
    archive_after: datetime | None = None
    created_at: datetime
    updated_at: datetime
    closed_at: datetime | None = None
    llm_selection: LlmSelection | None = None
    llm_selection_revision: int = 0


class SessionListResponse(BaseModel):
    items: list[SessionResponse]
    next_cursor: str | None = None


class SessionEventResponse(BaseModel):
    id: str
    session_id: str
    run_id: str | None = None
    sequence: int
    type: str
    payload: dict[str, Any]
    actor_source: str
    actor_id: str
    created_at: datetime


def session_to_response(session: ChatSession) -> SessionResponse:
    return SessionResponse(
        id=session.id,
        kind=session.kind.value if hasattr(session.kind, "value") else str(session.kind),
        status=session.status.value if hasattr(session.status, "value") else str(session.status),
        title=session.title,
        title_source=session.title_source.value if hasattr(session.title_source, "value") else str(session.title_source),
        scope=ScopeResponse(
            type=session.scope.type.value if hasattr(session.scope.type, "value") else str(session.scope.type),
            target_id=session.scope.target_id,
            suite_id=session.scope.suite_id,
            scenario_id=session.scope.scenario_id,
            lab_run_id=session.scope.lab_run_id,
        ),
        incident_id=session.incident_id,
        created_by_source=session.created_by_source.value if hasattr(session.created_by_source, "value") else str(session.created_by_source),
        created_by_actor_id=session.created_by_actor_id,
        has_operator_activity=session.has_operator_activity,
        last_activity_at=session.last_activity_at,
        archive_after=session.archive_after,
        created_at=session.created_at,
        updated_at=session.updated_at,
        closed_at=session.closed_at,
        llm_selection=session.llm_selection,
        llm_selection_revision=session.llm_selection_revision,
    )


def event_to_response(event: ChatSessionEvent) -> SessionEventResponse:
    actor_src = (
        event.actor_source.value
        if hasattr(event.actor_source, "value")
        else str(event.actor_source or "UNKNOWN")
    )
    return SessionEventResponse(
        id=event.id,
        session_id=event.session_id,
        run_id=event.run_id,
        sequence=event.sequence,
        type=event.event_type,
        payload=event.payload,
        actor_source=actor_src,
        actor_id=event.actor_id or "",
        created_at=event.created_at,
    )

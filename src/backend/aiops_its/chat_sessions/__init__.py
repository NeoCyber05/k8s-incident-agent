"""Chat Sessions domain and repository package."""

from aiops_its.chat_sessions.correlation import (
    CorrelationInput,
    IncidentCorrelationPolicy,
)
from aiops_its.chat_sessions.domain import (
    ActorSource,
    BindingKind,
    ChatActor,
    ChatActorSource,
    ChatChannelBinding,
    ChatHistoryMessage,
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
    SessionRunClaim,
    SessionScope,
    SessionStatus,
    TitleSource,
    TitleState,
)
from aiops_its.chat_sessions.repository import (
    IncidentAttachment,
    IncidentRepository,
    SessionBusyError,
    SessionClosedError,
    SessionNotFoundError,
    SessionRepository,
)

__all__ = [
    # Enums
    "IncidentStatus",
    "SessionKind",
    "SessionStatus",
    "ScopeType",
    "ActorSource",
    "ChatActorSource",
    "MessageRole",
    "ChatRunState",
    "BindingKind",
    "TitleSource",
    "TitleState",
    # Value Objects
    "SessionScope",
    "ChatActor",
    "ChatHistoryMessage",
    "ChatRunClaim",
    "SessionRunClaim",
    # Correlation
    "CorrelationInput",
    "IncidentCorrelationPolicy",
    # Entities
    "IncidentCase",
    "IncidentAlert",
    "ChatSession",
    "ChatMessage",
    "ChatRun",
    "ChatSessionEvent",
    "ChatChannelBinding",
    # Repositories & Errors
    "IncidentRepository",
    "SessionRepository",
    "IncidentAttachment",
    "SessionNotFoundError",
    "SessionBusyError",
    "SessionClosedError",
]

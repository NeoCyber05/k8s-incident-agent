"""Public request, model decision, and event contracts for chat."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, Field, field_validator, model_validator

ChatEventType = Literal[
    "run_started",
    "agent_message",
    "tool_started",
    "tool_completed",
    "action_proposed",
    "approval_resolved",
    "action_started",
    "action_completed",
    "verification_completed",
    "answer_started",
    "answer_delta",
    "run_completed",
    "error",
    "user_message",
    "scope_changed",
    "session_updated",
    "session_archived",
    "session_activated",
    "incident_status_changed",
    "channel_message_linked",
]


class ChatHistoryMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=8_000)


class ChatRequest(BaseModel):
    target_id: str = Field(min_length=1, max_length=128)
    message: str = Field(min_length=1, max_length=8_000)
    history: list[ChatHistoryMessage] = Field(default_factory=list, max_length=20)

    @field_validator("target_id")
    @classmethod
    def non_blank_target_id(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("target_id must not be blank")
        return value

    @field_validator("message")
    @classmethod
    def non_blank_message(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("message must not be blank")
        return value


class ChatToolCall(BaseModel):
    id: str = Field(min_length=1, max_length=128)
    name: str = Field(min_length=1, max_length=128)
    arguments: dict[str, Any] = Field(default_factory=dict)


class ChatDecision(BaseModel):
    kind: Literal["respond", "call_tool"]
    message: str = Field(default="", max_length=2_000)
    tool_calls: list[ChatToolCall] = Field(default_factory=list, max_length=8)

    @model_validator(mode="after")
    def validate_shape(self) -> "ChatDecision":
        if self.kind == "call_tool" and not self.tool_calls:
            raise ValueError("call_tool decisions must include at least one tool call")
        if self.kind == "respond" and self.tool_calls:
            raise ValueError("respond decisions cannot include tool calls")
        return self


class ChatEventEnvelope(BaseModel):
    session_id: UUID = Field(default_factory=uuid4)
    run_id: UUID
    sequence: int = Field(ge=1)
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    type: ChatEventType
    payload: dict[str, Any] = Field(default_factory=dict)

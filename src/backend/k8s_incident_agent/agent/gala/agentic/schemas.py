"""Structured decision contract for GALA+ investigator agents."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from k8s_incident_agent.agent.gala.models import InvestigatorOutput

RATIONALE_MAX_CHARS = 500


class AgentToolCall(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=64)
    args: dict[str, Any] = Field(default_factory=dict)


class InvestigatorDecision(BaseModel):
    """One ReAct step: gather more evidence with a tool, or conclude on the focus service."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["call_tool", "conclude"]
    rationale: str = ""
    tool_call: AgentToolCall | None = None
    conclusion: InvestigatorOutput | None = None

    @field_validator("rationale", mode="before")
    @classmethod
    def clip_rationale(cls, value: Any) -> Any:
        return value[:RATIONALE_MAX_CHARS] if isinstance(value, str) else value

    @model_validator(mode="after")
    def validate_shape(self) -> "InvestigatorDecision":
        if self.kind == "call_tool" and (self.tool_call is None or self.conclusion is not None):
            raise ValueError("call_tool decisions need tool_call and no conclusion")
        if self.kind == "conclude" and (self.conclusion is None or self.tool_call is not None):
            raise ValueError("conclude decisions need conclusion and no tool_call")
        return self

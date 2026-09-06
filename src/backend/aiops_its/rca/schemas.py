from datetime import datetime
from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, Field, StrictInt, field_validator

from aiops_its.rca.domain import RcaState
from aiops_its.rca.trace import TraceEventKind, TraceEventStatus


class RootCause(BaseModel):
    rank: int = Field(..., ge=1, description="Rank position starting at 1")
    title: str = Field(..., max_length=200, description="Concise root cause hypothesis title")
    explanation: str = Field(..., description="Evidence-backed reasoning")
    confidence: float = Field(..., ge=0.0, le=1.0, description="Confidence score between 0.0 and 1.0")
    evidence_ids: List[str] = Field(..., min_length=1, description="List of citing evidence IDs")


class SuggestedAction(BaseModel):
    priority: int = Field(..., ge=1, description="Priority ordering starting at 1")
    action: str = Field(..., max_length=300, description="Recommended operator diagnostic or mitigation check")
    reason: str = Field(..., description="Rationale for why this action should be performed")
    risk: Literal["LOW", "MEDIUM", "HIGH"] = Field(..., description="Action risk level")


class RcaAnalysisResult(BaseModel):
    summary: str = Field(..., max_length=500, description="Executive summary of the alert condition")
    root_causes: List[RootCause] = Field(..., description="Ranked candidate root causes")
    suggested_actions: List[SuggestedAction] = Field(default_factory=list, description="Recommended actions (max 5)")
    missing_data: List[str] = Field(default_factory=list, description="Unavailable context or unobserved telemetry")
    overall_confidence: float = Field(..., ge=0.0, le=1.0, description="Aggregated confidence metric")
    reasoning_steps: List[str] = Field(default_factory=list, description="Agent chain of thought reasoning steps in Vietnamese")

    @field_validator("root_causes")
    @classmethod
    def validate_unique_ranks(cls, v: List[RootCause]) -> List[RootCause]:
        ranks = [item.rank for item in v]
        if len(ranks) != len(set(ranks)):
            raise ValueError("Root causes must have unique sequential ranks")
        return v


class EvidenceSchema(BaseModel):
    id: str
    run_id: str
    type: str
    query_template_id: str
    parameters: Dict[str, Any] = {}
    time_range: Dict[str, Any] = {}
    checksum: str
    redacted_excerpt: str
    freshness: datetime
    parsed: List[Dict[str, Any]] = Field(default_factory=list)
    metadata: Dict[str, Any] = Field(default_factory=dict)


class TraceEventSchema(BaseModel):
    id: str
    sequence: StrictInt = Field(..., gt=0)
    phase: str
    kind: TraceEventKind
    status: TraceEventStatus
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    rationale_summary: Optional[str] = None
    tool: Optional[str] = None
    redacted_args: Dict[str, Any] = Field(default_factory=dict)
    observation_summary: Optional[str] = None
    evidence_ids: List[str] = Field(default_factory=list)


class RcaReportSchema(BaseModel):
    id: str
    run_id: str
    summary: str
    root_causes: List[RootCause]
    suggested_actions: List[SuggestedAction]
    missing_data: List[str] = []
    overall_confidence: float
    schema_version: str = "1.0"
    created_at: datetime
    agent_thoughts: List[str] = Field(default_factory=list)
    tool_calls: List[Dict[str, Any]] = Field(default_factory=list)
    trace_events: List[TraceEventSchema] = Field(default_factory=list)

    @field_validator("trace_events")
    @classmethod
    def validate_trace_sequence(cls, events: List[TraceEventSchema]) -> List[TraceEventSchema]:
        sequences = [event.sequence for event in events]
        if any(sequence <= 0 for sequence in sequences) or any(
            current <= previous for previous, current in zip(sequences, sequences[1:])
        ):
            raise ValueError("Trace event sequences must be strictly increasing positive integers")
        return events


class RcaRunDetailSchema(BaseModel):
    id: str
    alert_id: str
    analysis_version: int
    state: RcaState
    provider: Optional[str] = None
    model: Optional[str] = None
    started_at: datetime
    completed_at: Optional[datetime] = None
    error_code: Optional[str] = None
    evidences: List[EvidenceSchema] = []
    report: Optional[RcaReportSchema] = None

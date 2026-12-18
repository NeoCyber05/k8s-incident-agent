from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional
import uuid

from k8s_incident_agent.rca.trace import TraceEvent


class RcaState(str, Enum):
    QUEUED = "QUEUED"
    COLLECTING_CONTEXT = "COLLECTING_CONTEXT"
    ANALYZING = "ANALYZING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    INSUFFICIENT_DATA = "INSUFFICIENT_DATA"


@dataclass
class EvidenceReference:
    id: str
    run_id: str
    type: str  # "METRIC" | "LOG"
    query_template_id: str
    parameters: Dict[str, Any]
    time_range: Dict[str, Any]
    checksum: str
    redacted_excerpt: str
    freshness: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    parsed: List[Dict[str, Any]] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class RcaReport:
    id: str
    run_id: str
    summary: str
    root_causes: List[Dict[str, Any]]
    suggested_actions: List[Dict[str, Any]]
    missing_data: List[str]
    overall_confidence: float
    schema_version: str = "1.0"
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    agent_thoughts: List[str] = field(default_factory=list)
    tool_calls: List[Dict[str, Any]] = field(default_factory=list)
    trace_events: List[TraceEvent] = field(default_factory=list)
    hypotheses: List[Dict[str, Any]] = field(default_factory=list)


class RcaRun:
    def __init__(
        self,
        id: str,
        alert_id: str,
        analysis_version: int,
        state: RcaState,
        provider: Optional[str] = None,
        model: Optional[str] = None,
        started_at: Optional[datetime] = None,
        completed_at: Optional[datetime] = None,
        error_code: Optional[str] = None,
        evidences: Optional[List[EvidenceReference]] = None,
        report: Optional[RcaReport] = None,
        claimed_at: Optional[datetime] = None,
        available_at: Optional[datetime] = None,
        lease_expires_at: Optional[datetime] = None,
        claim_token: Optional[str] = None,
        claimed_by: Optional[str] = None,
        attempt: int = 0,
        last_error: Optional[str] = None,
        updated_at: Optional[datetime] = None,
        llm_execution: Optional[Dict[str, Any]] = None,
    ):
        self.id = id
        self.alert_id = alert_id
        self.analysis_version = analysis_version
        self.state = state
        self.provider = provider
        self.model = model
        now = datetime.now(timezone.utc)
        self.started_at = started_at or now
        self.completed_at = completed_at
        self.error_code = error_code
        self.evidences = evidences or []
        self.report = report
        self.claimed_at = claimed_at
        self.available_at = available_at or self.started_at
        self.lease_expires_at = lease_expires_at
        self.claim_token = claim_token
        self.claimed_by = claimed_by
        self.attempt = attempt
        self.last_error = last_error
        self.updated_at = updated_at or self.started_at
        self.llm_execution = llm_execution

    @classmethod
    def create(cls, alert_id: str, analysis_version: int = 1) -> "RcaRun":
        now = datetime.now(timezone.utc)
        return cls(
            id=str(uuid.uuid4()),
            alert_id=alert_id,
            analysis_version=analysis_version,
            state=RcaState.QUEUED,
            started_at=now,
            available_at=now,
            updated_at=now,
            attempt=0,
        )

    def transition_to(self, new_state: RcaState, error_code: Optional[str] = None) -> None:
        self.state = new_state
        self.updated_at = datetime.now(timezone.utc)
        if error_code is not None:
            self.error_code = error_code
        if new_state in (RcaState.COMPLETED, RcaState.FAILED, RcaState.INSUFFICIENT_DATA):
            self.completed_at = datetime.now(timezone.utc)
            self.claimed_at = None
            self.claim_token = None
            self.claimed_by = None
            self.lease_expires_at = None

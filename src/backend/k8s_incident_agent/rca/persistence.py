from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from k8s_incident_agent.rca.domain import EvidenceReference, RcaReport, RcaRun, RcaState
from k8s_incident_agent.rca.trace import trace_event_from_dict


def _ensure_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


@dataclass
class EvidenceReferenceModel:
    id: str = ""
    run_id: str = ""
    type: str = ""
    query_template_id: str = ""
    parameters: Dict[str, Any] = field(default_factory=dict)
    time_range: Dict[str, Any] = field(default_factory=dict)
    checksum: str = ""
    redacted_excerpt: str = ""
    parsed: List[Dict[str, Any]] = field(default_factory=list)
    profile_metadata: Dict[str, Any] = field(default_factory=dict)
    freshness: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def to_domain(self) -> EvidenceReference:
        return EvidenceReference(
            id=self.id,
            run_id=self.run_id,
            type=self.type,
            query_template_id=self.query_template_id,
            parameters=self.parameters or {},
            time_range=self.time_range or {},
            checksum=self.checksum,
            redacted_excerpt=self.redacted_excerpt,
            freshness=self.freshness,
            parsed=self.parsed or [],
            metadata=self.profile_metadata or {},
        )


@dataclass
class RcaReportModel:
    id: str = ""
    run_id: str = ""
    summary: str = ""
    root_causes: List[Dict[str, Any]] = field(default_factory=list)
    suggested_actions: List[Dict[str, Any]] = field(default_factory=list)
    missing_data: List[str] = field(default_factory=list)
    overall_confidence: float = 0.0
    schema_version: str = "1.0"
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    agent_thoughts: Optional[List[str]] = field(default_factory=list)
    tool_calls: Optional[List[Dict[str, Any]]] = field(default_factory=list)
    trace_events: Optional[List[Dict[str, Any]]] = field(default_factory=list)
    hypotheses: Optional[List[Dict[str, Any]]] = field(default_factory=list)

    def to_domain(self) -> RcaReport:
        return RcaReport(
            id=self.id,
            run_id=self.run_id,
            summary=self.summary,
            root_causes=self.root_causes or [],
            suggested_actions=self.suggested_actions or [],
            missing_data=self.missing_data or [],
            overall_confidence=self.overall_confidence,
            schema_version=self.schema_version,
            created_at=self.created_at,
            agent_thoughts=self.agent_thoughts or [],
            tool_calls=self.tool_calls or [],
            trace_events=[trace_event_from_dict(event) for event in (self.trace_events or [])],
            hypotheses=self.hypotheses or [],
        )


@dataclass
class RcaRunModel:
    id: str = ""
    alert_id: str = ""
    analysis_version: int = 1
    state: str = RcaState.QUEUED.value
    provider: Optional[str] = None
    model: Optional[str] = None
    llm_execution: Optional[Dict[str, Any]] = None
    started_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    claimed_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    error_code: Optional[str] = None
    available_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    lease_expires_at: Optional[datetime] = None
    claim_token: Optional[str] = None
    claimed_by: Optional[str] = None
    attempt: int = 0
    last_error: Optional[str] = None
    updated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    evidences: List[EvidenceReferenceModel] = field(default_factory=list)
    report: Optional[RcaReportModel] = None

    def to_domain(self) -> RcaRun:
        domain_evidences = [e.to_domain() for e in self.evidences]
        domain_report = self.report.to_domain() if self.report else None
        return RcaRun(
            id=self.id,
            alert_id=self.alert_id,
            analysis_version=self.analysis_version,
            state=RcaState(self.state),
            provider=self.provider,
            model=self.model,
            started_at=_ensure_utc(self.started_at),
            completed_at=_ensure_utc(self.completed_at),
            error_code=self.error_code,
            evidences=domain_evidences,
            report=domain_report,
            claimed_at=_ensure_utc(self.claimed_at),
            available_at=_ensure_utc(self.available_at),
            lease_expires_at=_ensure_utc(self.lease_expires_at),
            claim_token=self.claim_token,
            claimed_by=self.claimed_by,
            attempt=self.attempt,
            last_error=self.last_error,
            updated_at=_ensure_utc(self.updated_at),
            llm_execution=self.llm_execution,
        )


import k8s_incident_agent.rca.live_trace  # noqa: F401,E402

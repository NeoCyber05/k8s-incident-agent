"""Pydantic schemas and DTOs for Incident Read API."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from pydantic import BaseModel, Field

from k8s_incident_agent.chat_sessions.domain import IncidentStatus


class ObservedSubjectRef(BaseModel):
    kind: Literal["application", "device", "location", "unknown"]
    id: str
    display_name: str
    source_id: str | None = None


class IncidentListItem(BaseModel):
    id: str
    title: str
    status: IncidentStatus
    current_severity: str  # "critical", "warning", "info", "unknown"
    primary_subject: ObservedSubjectRef
    alert_count: int
    opened_at: datetime
    last_operational_activity_at: datetime
    activity_time_estimated: bool


class IncidentListResponse(BaseModel):
    items: list[IncidentListItem]
    next_cursor: str | None = None
    total: int


class IncidentSummaryResponse(BaseModel):
    open_count: int
    recovery_pending_count: int
    closed_count: int
    critical_count: int
    warning_count: int
    info_count: int
    unknown_severity_count: int


class LinkedAlertSummary(BaseModel):
    id: str
    fingerprint: str
    alert_name: str
    service: str
    environment: str
    severity: str
    status: str
    starts_at: datetime
    ends_at: datetime | None = None
    labels: dict[str, Any] = Field(default_factory=dict)
    annotations: dict[str, Any] = Field(default_factory=dict)
    attached_at: datetime
    resolved_at: datetime | None = None
    latest_rca_state: str | None = None
    latest_rca_run_id: str | None = None


class IncidentDetailResponse(BaseModel):
    id: str
    title: str
    status: IncidentStatus
    current_severity: str
    primary_subject: ObservedSubjectRef
    correlation_key: str
    correlation_rule_label: str
    affected_subjects_status: str = "unknown"
    opened_at: datetime
    recovery_started_at: datetime | None = None
    close_after: datetime | None = None
    closed_at: datetime | None = None
    last_operational_activity_at: datetime
    activity_time_estimated: bool
    session_id: str | None = None
    alerts: list[LinkedAlertSummary] = Field(default_factory=list)

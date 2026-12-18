from datetime import datetime
from typing import Dict, List, Optional
from pydantic import BaseModel, Field

from k8s_incident_agent.alerts.domain import AlertStatus


class IncidentSummarySchema(BaseModel):
    id: str
    status: str
    session_id: str
    recovery_close_after: Optional[datetime] = None


class AlertItemSchema(BaseModel):
    id: str
    fingerprint: str
    alert_name: str
    service: str
    environment: str
    severity: str
    status: AlertStatus
    starts_at: datetime
    ends_at: Optional[datetime] = None
    labels: Dict[str, str] = {}
    annotations: Dict[str, str] = {}
    received_at: datetime
    version: int
    incident: Optional[IncidentSummarySchema] = None


class AlertListResponse(BaseModel):
    items: List[AlertItemSchema]
    next_cursor: Optional[str] = None
    total: int


class WebhookIngestionResponse(BaseModel):
    accepted: int = Field(0, description="Count of newly raised alerts")
    duplicate: int = Field(0, description="Count of duplicate or unchanged alerts")
    resolved: int = Field(0, description="Count of resolved alerts")
    rejected: int = Field(0, description="Count of rejected alerts")

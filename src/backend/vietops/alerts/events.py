from datetime import datetime
from typing import Dict, Optional
from pydantic import BaseModel


class AlertRaisedV1(BaseModel):
    alert_id: str
    fingerprint: str
    alert_name: str
    service: str
    environment: str
    severity: str
    starts_at: datetime
    labels: Dict[str, str] = {}
    annotations: Dict[str, str] = {}


class AlertResolvedV1(BaseModel):
    alert_id: str
    fingerprint: str
    alert_name: str
    service: str
    environment: str
    ends_at: datetime

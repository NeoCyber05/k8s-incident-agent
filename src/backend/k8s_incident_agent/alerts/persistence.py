"""Domain-compatible model for operational alerts (SQL-free pure dataclass)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from k8s_incident_agent.alerts.domain import AlertRecord, AlertStatus, compute_alert_content_hash


@dataclass
class AlertRecordModel:
    id: str
    fingerprint: str
    alert_name: str
    service: str
    environment: str
    severity: str
    status: str
    starts_at: datetime
    ends_at: Optional[datetime] = None
    labels: Dict[str, Any] = field(default_factory=dict)
    annotations: Dict[str, Any] = field(default_factory=dict)
    received_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    version: int = 1
    last_seen_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    content_hash: str = ""

    def to_domain(self) -> AlertRecord:
        return AlertRecord(
            id=self.id,
            fingerprint=self.fingerprint,
            alert_name=self.alert_name,
            service=self.service,
            environment=self.environment,
            severity=self.severity,
            status=AlertStatus(self.status),
            starts_at=self.starts_at,
            ends_at=self.ends_at,
            labels=self.labels or {},
            annotations=self.annotations or {},
            received_at=self.received_at,
            version=self.version,
            last_seen_at=self.last_seen_at,
            content_hash=self.content_hash,
        )

    @classmethod
    def from_domain(cls, entity: AlertRecord) -> AlertRecordModel:
        return cls(
            id=entity.id,
            fingerprint=entity.fingerprint,
            alert_name=entity.alert_name,
            service=entity.service,
            environment=entity.environment,
            severity=entity.severity,
            status=entity.status.value,
            starts_at=entity.starts_at,
            ends_at=entity.ends_at,
            labels=entity.labels,
            annotations=entity.annotations,
            received_at=entity.received_at,
            version=entity.version,
            last_seen_at=entity.last_seen_at,
            content_hash=entity.content_hash
            or compute_alert_content_hash(
                severity=entity.severity,
                service=entity.service,
                environment=entity.environment,
                labels=entity.labels,
                annotations=entity.annotations,
            ),
        )

from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, Optional
import uuid


class AlertStatus(str, Enum):
    FIRING = "FIRING"
    RESOLVED = "RESOLVED"


@dataclass
class AlertTransitionResult:
    changed: bool
    should_start_rca: bool


class AlertRecord:
    def __init__(
        self,
        id: str,
        fingerprint: str,
        alert_name: str,
        service: str,
        environment: str,
        severity: str,
        status: AlertStatus,
        starts_at: datetime,
        ends_at: Optional[datetime] = None,
        labels: Optional[Dict[str, str]] = None,
        annotations: Optional[Dict[str, str]] = None,
        received_at: Optional[datetime] = None,
        version: int = 1,
    ):
        self.id = id
        self.fingerprint = fingerprint
        self.alert_name = alert_name
        self.service = service
        self.environment = environment
        self.severity = severity
        self.status = status
        self.starts_at = starts_at
        self.ends_at = ends_at
        self.labels = labels or {}
        self.annotations = annotations or {}
        self.received_at = received_at or datetime.now(timezone.utc)
        self.version = version

    @classmethod
    def raise_alert(
        cls,
        fingerprint: str,
        alert_name: str,
        service: str,
        environment: str,
        severity: str,
        starts_at: datetime,
        labels: Optional[Dict[str, str]] = None,
        annotations: Optional[Dict[str, str]] = None,
    ) -> "AlertRecord":
        return cls(
            id=str(uuid.uuid4()),
            fingerprint=fingerprint,
            alert_name=alert_name,
            service=service,
            environment=environment,
            severity=severity,
            status=AlertStatus.FIRING,
            starts_at=starts_at,
            ends_at=None,
            labels=labels,
            annotations=annotations,
            received_at=datetime.now(timezone.utc),
            version=1,
        )

    def apply_firing(self, starts_at: datetime) -> AlertTransitionResult:
        """Handle incoming firing alert with same fingerprint."""
        if self.status == AlertStatus.FIRING:
            # Already firing, no lifecycle transition, do not restart RCA
            return AlertTransitionResult(changed=False, should_start_rca=False)

        # Transition from RESOLVED back to FIRING
        self.status = AlertStatus.FIRING
        self.starts_at = starts_at
        self.ends_at = None
        self.version += 1
        return AlertTransitionResult(changed=True, should_start_rca=True)

    def apply_resolved(self, ends_at: datetime) -> AlertTransitionResult:
        """Handle incoming resolved alert."""
        if self.status == AlertStatus.RESOLVED:
            return AlertTransitionResult(changed=False, should_start_rca=False)

        self.status = AlertStatus.RESOLVED
        self.ends_at = ends_at
        self.version += 1
        return AlertTransitionResult(changed=True, should_start_rca=False)

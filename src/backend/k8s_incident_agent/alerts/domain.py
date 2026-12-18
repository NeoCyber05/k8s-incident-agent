from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, Optional
import hashlib
import json
import uuid


class AlertStatus(str, Enum):
    FIRING = "FIRING"
    RESOLVED = "RESOLVED"


@dataclass
class AlertTransitionResult:
    changed: bool
    should_start_rca: bool
    content_changed: bool = False
    should_enqueue_initial: bool = False
    should_enqueue_resolved: bool = False


def compute_alert_content_hash(
    *,
    severity: str,
    service: str,
    environment: str,
    labels: Optional[Dict[str, Any]] = None,
    annotations: Optional[Dict[str, Any]] = None,
) -> str:
    """SHA-256 of canonical mutable alert content (stable key ordering).

    Includes allow-listed mutable fields only. Timestamps and provider
    transport metadata must not be part of the hash.
    """

    def _stable(value: Any) -> Any:
        if isinstance(value, dict):
            return {str(key): _stable(value[key]) for key in sorted(value)}
        if isinstance(value, list):
            return [_stable(item) for item in value]
        return value

    payload = {
        "severity": severity,
        "service": service,
        "environment": environment,
        "labels": _stable(labels or {}),
        "annotations": _stable(annotations or {}),
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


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
        last_seen_at: Optional[datetime] = None,
        content_hash: Optional[str] = None,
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
        self.last_seen_at = last_seen_at or self.received_at
        self.content_hash = content_hash or compute_alert_content_hash(
            severity=self.severity,
            service=self.service,
            environment=self.environment,
            labels=self.labels,
            annotations=self.annotations,
        )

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
        now = datetime.now(timezone.utc)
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
            received_at=now,
            version=1,
            last_seen_at=now,
            content_hash=compute_alert_content_hash(
                severity=severity,
                service=service,
                environment=environment,
                labels=labels,
                annotations=annotations,
            ),
        )

    def _apply_content_snapshot(
        self,
        *,
        severity: str,
        service: str,
        environment: str,
        labels: Dict[str, str],
        annotations: Dict[str, str],
        alert_name: Optional[str] = None,
    ) -> str:
        self.severity = severity
        self.service = service
        self.environment = environment
        self.labels = dict(labels)
        self.annotations = dict(annotations)
        if alert_name is not None:
            self.alert_name = alert_name
        self.content_hash = compute_alert_content_hash(
            severity=self.severity,
            service=self.service,
            environment=self.environment,
            labels=self.labels,
            annotations=self.annotations,
        )
        return self.content_hash

    def apply_firing(
        self,
        starts_at: datetime,
        *,
        severity: Optional[str] = None,
        service: Optional[str] = None,
        environment: Optional[str] = None,
        labels: Optional[Dict[str, str]] = None,
        annotations: Optional[Dict[str, str]] = None,
        alert_name: Optional[str] = None,
        seen_at: Optional[datetime] = None,
    ) -> AlertTransitionResult:
        """Handle incoming firing alert with same fingerprint."""
        now = seen_at or datetime.now(timezone.utc)
        next_severity = severity if severity is not None else self.severity
        next_service = service if service is not None else self.service
        next_environment = environment if environment is not None else self.environment
        next_labels = labels if labels is not None else self.labels
        next_annotations = annotations if annotations is not None else self.annotations
        next_hash = compute_alert_content_hash(
            severity=next_severity,
            service=next_service,
            environment=next_environment,
            labels=next_labels,
            annotations=next_annotations,
        )

        if self.status == AlertStatus.FIRING:
            self.last_seen_at = now
            if next_hash == self.content_hash:
                # Heartbeat: identical content, touch last_seen_at only.
                return AlertTransitionResult(
                    changed=False,
                    should_start_rca=False,
                    content_changed=False,
                )

            self._apply_content_snapshot(
                severity=next_severity,
                service=next_service,
                environment=next_environment,
                labels=next_labels,
                annotations=next_annotations,
                alert_name=alert_name,
            )
            return AlertTransitionResult(
                changed=True,
                should_start_rca=False,
                content_changed=True,
            )

        # Transition from RESOLVED back to FIRING
        self.status = AlertStatus.FIRING
        self.starts_at = starts_at
        self.ends_at = None
        self.version += 1
        self.last_seen_at = now
        self._apply_content_snapshot(
            severity=next_severity,
            service=next_service,
            environment=next_environment,
            labels=next_labels,
            annotations=next_annotations,
            alert_name=alert_name,
        )
        return AlertTransitionResult(
            changed=True,
            should_start_rca=True,
            content_changed=True,
            should_enqueue_initial=True,
        )

    def apply_resolved(
        self,
        ends_at: datetime,
        *,
        seen_at: Optional[datetime] = None,
    ) -> AlertTransitionResult:
        """Handle incoming resolved alert."""
        if self.status == AlertStatus.RESOLVED:
            return AlertTransitionResult(
                changed=False,
                should_start_rca=False,
                should_enqueue_resolved=False,
            )

        self.status = AlertStatus.RESOLVED
        self.ends_at = ends_at
        self.version += 1
        self.last_seen_at = seen_at or datetime.now(timezone.utc)
        return AlertTransitionResult(
            changed=True,
            should_start_rca=False,
            should_enqueue_resolved=True,
        )


def is_predictive(alert: "AlertRecord") -> bool:
    """Trend-based early warning (Prometheus predict_linear rules), not an outage yet."""
    return str((alert.labels or {}).get("predictive", "")).strip().lower() == "true"

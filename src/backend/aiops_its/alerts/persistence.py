from datetime import datetime, timezone
from typing import Any, Dict, Optional
from sqlalchemy import DateTime, Index, Integer, JSON, String
from sqlalchemy.orm import Mapped, mapped_column

from aiops_its.alerts.domain import AlertRecord, AlertStatus, compute_alert_content_hash
from aiops_its.platform_kernel.database import Base


class AlertRecordModel(Base):
    __tablename__ = "alert_record"
    __table_args__ = (
        Index("uq_alert_record_fingerprint", "fingerprint", unique=True),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    fingerprint: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    alert_name: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    service: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    environment: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    severity: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ends_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    labels: Mapped[Dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    annotations: Mapped[Dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)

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
    def from_domain(cls, entity: AlertRecord) -> "AlertRecordModel":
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

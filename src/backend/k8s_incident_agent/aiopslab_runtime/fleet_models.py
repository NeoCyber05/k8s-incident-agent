"""Models and DTOs for the AIOpsLab Application Fleet domain."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict


class ObservedTargetState(str, Enum):
    UNKNOWN = "UNKNOWN"
    PROVISIONING = "PROVISIONING"
    READY = "READY"
    DEGRADED = "DEGRADED"
    RECONCILING = "RECONCILING"
    FAILED = "FAILED"


class FrozenModel(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class WorkloadStatus(FrozenModel):
    name: str
    ready: bool


class EndpointStatus(FrozenModel):
    name: str
    ready: bool


class TargetStatus(FrozenModel):
    application_id: str
    cluster: str
    namespace: str
    state: ObservedTargetState
    reason_code: str | None = None
    checked_at: datetime
    telemetry_observed_at: datetime | None = None
    workloads: tuple[WorkloadStatus, ...] = ()
    endpoints: tuple[EndpointStatus, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "application_id": self.application_id,
            "cluster": self.cluster,
            "namespace": self.namespace,
            "state": self.state.value if isinstance(self.state, Enum) else str(self.state),
            "reason_code": self.reason_code,
            "checked_at": self.checked_at.isoformat(),
            "telemetry_observed_at": (
                self.telemetry_observed_at.isoformat() if self.telemetry_observed_at else None
            ),
            "workloads": [{"name": w.name, "ready": w.ready} for w in self.workloads],
            "endpoints": [{"name": e.name, "ready": e.ready} for e in self.endpoints],
        }


@dataclass(frozen=True)
class TargetObservation:
    workloads: tuple[WorkloadStatus, ...] = ()
    endpoints: tuple[EndpointStatus, ...] = ()
    telemetry_fresh: bool = False
    telemetry_observed_at: datetime | None = None
    baseline_success_ratio: float | None = None
    reason_code: str | None = None
    is_ready: bool = False
    error_message: str | None = None

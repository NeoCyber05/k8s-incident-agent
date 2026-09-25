"""Durable lab-run lifecycle and persistence mapping."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any
import uuid

from sqlalchemy import Boolean, DateTime, Index, JSON, String
from sqlalchemy.orm import Mapped, mapped_column

from aiops_its.platform_kernel.database import Base


class LabRunState(str, Enum):
    QUEUED = "QUEUED"
    WAITING_FOR_TARGET = "WAITING_FOR_TARGET"
    ACQUIRING_LEASE = "ACQUIRING_LEASE"
    PREPARING_APPLICATION = "PREPARING_APPLICATION"
    VERIFYING_BASELINE = "VERIFYING_BASELINE"
    STARTING_WORKLOAD = "STARTING_WORKLOAD"
    STARTING_EXPERIMENT_WORKLOAD = "STARTING_EXPERIMENT_WORKLOAD"
    INJECTING_FAULT = "INJECTING_FAULT"
    OBSERVING = "OBSERVING"
    ALERT_DETECTED = "ALERT_DETECTED"
    RCA_RUNNING = "RCA_RUNNING"
    AWAITING_MANUAL_RECOVERY = "AWAITING_MANUAL_RECOVERY"
    RECOVERING = "RECOVERING"
    VERIFYING_RECOVERY = "VERIFYING_RECOVERY"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    TIMED_OUT = "TIMED_OUT"
    CANCELLED = "CANCELLED"


class RecoveryStatus(str, Enum):
    NOT_REQUIRED = "NOT_REQUIRED"
    PENDING = "PENDING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"


TERMINAL_STATES = {
    LabRunState.COMPLETED,
    LabRunState.FAILED,
    LabRunState.TIMED_OUT,
    LabRunState.CANCELLED,
}

_NEXT_STATES: dict[LabRunState, set[LabRunState]] = {
    LabRunState.QUEUED: {
        LabRunState.WAITING_FOR_TARGET,
        LabRunState.ACQUIRING_LEASE,
        LabRunState.PREPARING_APPLICATION,
    },
    LabRunState.WAITING_FOR_TARGET: {LabRunState.ACQUIRING_LEASE},
    LabRunState.ACQUIRING_LEASE: {LabRunState.VERIFYING_BASELINE},
    LabRunState.PREPARING_APPLICATION: {LabRunState.VERIFYING_BASELINE},
    LabRunState.VERIFYING_BASELINE: {
        LabRunState.STARTING_EXPERIMENT_WORKLOAD,
        LabRunState.STARTING_WORKLOAD,
    },
    LabRunState.STARTING_EXPERIMENT_WORKLOAD: {LabRunState.INJECTING_FAULT},
    LabRunState.STARTING_WORKLOAD: {LabRunState.INJECTING_FAULT},
    LabRunState.INJECTING_FAULT: {LabRunState.OBSERVING},
    LabRunState.OBSERVING: {LabRunState.ALERT_DETECTED},
    LabRunState.ALERT_DETECTED: {LabRunState.RCA_RUNNING, LabRunState.AWAITING_MANUAL_RECOVERY},
    LabRunState.RCA_RUNNING: {LabRunState.RECOVERING},
    LabRunState.AWAITING_MANUAL_RECOVERY: {LabRunState.RECOVERING},
    LabRunState.RECOVERING: {LabRunState.VERIFYING_RECOVERY},
    LabRunState.VERIFYING_RECOVERY: {LabRunState.COMPLETED},
}


DEFAULT_MANUAL_HOLD_SECONDS = 3600


class InvalidLabRunTransition(ValueError):
    pass


@dataclass
class LabRun:
    id: str
    suite_id: str
    scenario_id: str
    application_id: str
    problem_id: str
    namespace: str
    telemetry_source: str
    environment: str
    execution_mode: str
    baseline_timeout_seconds: int = 300
    alert_timeout_seconds: int = 300
    recovery_timeout_seconds: int = 300
    # Manual investigation keeps the fault active and skips automatic RCA so an
    # operator can drive the agent; recovery waits for request_recovery() or the hold limit.
    manual_investigation: bool = False
    manual_hold_seconds: int = DEFAULT_MANUAL_HOLD_SECONDS
    recovery_requested: bool = False
    state: LabRunState = LabRunState.QUEUED
    recovery_status: RecoveryStatus = RecoveryStatus.NOT_REQUIRED
    fault_injected: bool = False
    mutation_attempted: bool = False
    pending_terminal_state: LabRunState | None = None
    runtime_run_id: str | None = None
    runtime_session_id: str | None = None
    lease_name: str | None = None
    mutation_receipt_name: str | None = None
    target_generation: str | None = None
    alert_id: str | None = None
    rca_run_id: str | None = None
    failure_code: str | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    claimed_at: datetime | None = None
    transitions: list[dict[str, str]] = field(default_factory=list)

    @classmethod
    def create(cls, *, now: datetime | None = None, **values: Any) -> "LabRun":
        timestamp = now or datetime.now(timezone.utc)
        run = cls(id=str(uuid.uuid4()), created_at=timestamp, updated_at=timestamp, **values)
        run.transitions.append({"state": run.state.value, "at": timestamp.isoformat()})
        return run

    def transition_to(self, state: LabRunState, now: datetime | None = None) -> None:
        if state == self.state:
            return
        if state is LabRunState.COMPLETED and (
            self.fault_injected and self.recovery_status is not RecoveryStatus.SUCCEEDED
        ):
            raise InvalidLabRunTransition("a faulted run cannot complete before recovery succeeds")
        allowed = _NEXT_STATES.get(self.state, set())
        if state not in allowed:
            raise InvalidLabRunTransition(f"cannot transition from {self.state.value} to {state.value}")
        self._set_state(state, now)

    def request_recovery(self) -> None:
        if self.state is not LabRunState.AWAITING_MANUAL_RECOVERY:
            raise InvalidLabRunTransition(f"cannot request recovery from {self.state.value}")
        self.recovery_requested = True

    def fail(self, code: str, *, timed_out: bool = False, cancelled: bool = False) -> LabRunState:
        terminal = (
            LabRunState.CANCELLED if cancelled else LabRunState.TIMED_OUT if timed_out else LabRunState.FAILED
        )
        self.failure_code = code
        if self.fault_injected or self.mutation_attempted:
            self.pending_terminal_state = terminal
            self.recovery_status = RecoveryStatus.PENDING
            self._set_state(LabRunState.RECOVERING)
        else:
            self._set_state(terminal)
        return terminal

    def complete_recovery(self, *, succeeded: bool) -> None:
        target_status = RecoveryStatus.SUCCEEDED if succeeded else RecoveryStatus.FAILED
        if self.recovery_status is target_status and self.state in TERMINAL_STATES:
            return
        self.recovery_status = target_status
        if self.pending_terminal_state is not None:
            terminal = self.pending_terminal_state
            self.pending_terminal_state = None
            self._set_state(terminal if succeeded else LabRunState.FAILED)

    def _set_state(self, state: LabRunState, now: datetime | None = None) -> None:
        timestamp = now or datetime.now(timezone.utc)
        self.state = state
        self.updated_at = timestamp
        self.transitions.append({"state": state.value, "at": timestamp.isoformat()})

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.id,
            "suite_id": self.suite_id,
            "scenario_id": self.scenario_id,
            "application_id": self.application_id,
            "namespace": self.namespace,
            "telemetry_source": self.telemetry_source,
            "environment": self.environment,
            "execution_mode": self.execution_mode,
            "baseline_timeout_seconds": self.baseline_timeout_seconds,
            "alert_timeout_seconds": self.alert_timeout_seconds,
            "recovery_timeout_seconds": self.recovery_timeout_seconds,
            "manual_investigation": self.manual_investigation,
            "manual_hold_seconds": self.manual_hold_seconds,
            "recovery_requested": self.recovery_requested,
            "state": self.state.value,
            "recovery_status": self.recovery_status.value,
            "mutation_attempted": self.mutation_attempted,
            "target_generation": self.target_generation,
            "runtime_session_id": self.runtime_session_id,
            "lease_name": self.lease_name,
            "mutation_receipt_name": self.mutation_receipt_name,
            "failure_code": self.failure_code,
            "alert_id": self.alert_id,
            "rca_run_id": self.rca_run_id,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
            "transitions": list(self.transitions),
        }


class LabRunModel(Base):
    __tablename__ = "lab_run"
    __table_args__ = (
        Index("ix_lab_run_claim", "state", "claimed_at", "created_at"),
        Index("ix_lab_run_scope", "telemetry_source", "application_id", "namespace", "state"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    suite_id: Mapped[str] = mapped_column(String(128), nullable=False)
    scenario_id: Mapped[str] = mapped_column(String(128), nullable=False)
    application_id: Mapped[str] = mapped_column(String(128), nullable=False)
    problem_id: Mapped[str] = mapped_column(String(256), nullable=False)
    namespace: Mapped[str] = mapped_column(String(128), nullable=False)
    telemetry_source: Mapped[str] = mapped_column(String(128), nullable=False)
    environment: Mapped[str] = mapped_column(String(64), nullable=False)
    execution_mode: Mapped[str] = mapped_column(String(32), nullable=False)
    baseline_timeout_seconds: Mapped[int] = mapped_column(nullable=False, default=300)
    alert_timeout_seconds: Mapped[int] = mapped_column(nullable=False, default=300)
    recovery_timeout_seconds: Mapped[int] = mapped_column(nullable=False, default=300)
    manual_investigation: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    manual_hold_seconds: Mapped[int] = mapped_column(nullable=False, default=DEFAULT_MANUAL_HOLD_SECONDS)
    recovery_requested: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    state: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    recovery_status: Mapped[str] = mapped_column(String(32), nullable=False)
    fault_injected: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    mutation_attempted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    pending_terminal_state: Mapped[str | None] = mapped_column(String(32), nullable=True)
    runtime_run_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    runtime_session_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    lease_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    mutation_receipt_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    target_generation: Mapped[str | None] = mapped_column(String(64), nullable=True)
    alert_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    rca_run_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    failure_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    transitions: Mapped[list[dict[str, str]]] = mapped_column(JSON, nullable=False, default=list)

    @classmethod
    def from_domain(cls, run: LabRun) -> "LabRunModel":
        return cls(id=run.id, **cls._values(run))

    def update_from_domain(self, run: LabRun) -> None:
        for key, value in self._values(run).items():
            setattr(self, key, value)

    @staticmethod
    def _values(run: LabRun) -> dict[str, Any]:
        return {
            "suite_id": run.suite_id, "scenario_id": run.scenario_id,
            "application_id": run.application_id, "problem_id": run.problem_id,
            "namespace": run.namespace, "telemetry_source": run.telemetry_source,
            "environment": run.environment, "execution_mode": run.execution_mode,
            "baseline_timeout_seconds": run.baseline_timeout_seconds,
            "alert_timeout_seconds": run.alert_timeout_seconds,
            "recovery_timeout_seconds": run.recovery_timeout_seconds,
            "manual_investigation": run.manual_investigation,
            "manual_hold_seconds": run.manual_hold_seconds,
            "recovery_requested": run.recovery_requested,
            "state": run.state.value, "recovery_status": run.recovery_status.value,
            "fault_injected": run.fault_injected,
            "mutation_attempted": run.mutation_attempted,
            "pending_terminal_state": run.pending_terminal_state.value if run.pending_terminal_state else None,
            "runtime_run_id": run.runtime_run_id,
            "runtime_session_id": run.runtime_session_id,
            "lease_name": run.lease_name,
            "mutation_receipt_name": run.mutation_receipt_name,
            "target_generation": run.target_generation,
            "alert_id": run.alert_id,
            "rca_run_id": run.rca_run_id, "failure_code": run.failure_code,
            "created_at": run.created_at, "updated_at": run.updated_at,
            "claimed_at": run.claimed_at, "transitions": list(run.transitions),
        }

    def to_domain(self) -> LabRun:
        return LabRun(
            id=self.id, suite_id=self.suite_id, scenario_id=self.scenario_id,
            application_id=self.application_id, problem_id=self.problem_id,
            namespace=self.namespace, telemetry_source=self.telemetry_source,
            environment=self.environment, execution_mode=self.execution_mode,
            baseline_timeout_seconds=self.baseline_timeout_seconds,
            alert_timeout_seconds=self.alert_timeout_seconds,
            recovery_timeout_seconds=self.recovery_timeout_seconds,
            manual_investigation=self.manual_investigation,
            manual_hold_seconds=self.manual_hold_seconds,
            recovery_requested=self.recovery_requested,
            state=LabRunState(self.state), recovery_status=RecoveryStatus(self.recovery_status),
            fault_injected=self.fault_injected,
            mutation_attempted=self.mutation_attempted,
            pending_terminal_state=LabRunState(self.pending_terminal_state) if self.pending_terminal_state else None,
            runtime_run_id=self.runtime_run_id,
            runtime_session_id=self.runtime_session_id,
            lease_name=self.lease_name,
            mutation_receipt_name=self.mutation_receipt_name,
            target_generation=self.target_generation,
            alert_id=self.alert_id, rca_run_id=self.rca_run_id,
            failure_code=self.failure_code, created_at=self.created_at, updated_at=self.updated_at,
            claimed_at=self.claimed_at, transitions=list(self.transitions or []),
        )

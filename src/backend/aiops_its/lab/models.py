"""Durable lab-run lifecycle and persistence mapping."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any
import uuid

Base = object
Mapped = Any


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
    AWAITING_DEMO_RECOVERY = "AWAITING_DEMO_RECOVERY"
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
    LabRunState.RCA_RUNNING: {LabRunState.RECOVERING, LabRunState.AWAITING_DEMO_RECOVERY},
    LabRunState.AWAITING_MANUAL_RECOVERY: {LabRunState.RECOVERING},
    LabRunState.AWAITING_DEMO_RECOVERY: {LabRunState.RECOVERING},
    LabRunState.RECOVERING: {LabRunState.VERIFYING_RECOVERY},
    LabRunState.VERIFYING_RECOVERY: {LabRunState.COMPLETED},
}


_RECOVERY_REQUESTABLE_STATES = {
    LabRunState.OBSERVING,
    LabRunState.ALERT_DETECTED,
    LabRunState.RCA_RUNNING,
    LabRunState.AWAITING_MANUAL_RECOVERY,
    LabRunState.AWAITING_DEMO_RECOVERY,
}


DEFAULT_MANUAL_HOLD_SECONDS = 3600
DEFAULT_DEMO_HOLD_SECONDS = 600
MIN_DEMO_HOLD_SECONDS = 60
MAX_DEMO_HOLD_SECONDS = 1800
IOT_GLOBAL_SCOPE_KEY = "its_simulator:global"


class InvalidLabRunTransition(ValueError):
    pass


@dataclass
class LabRun:
    id: str
    suite_id: str
    scenario_id: str
    problem_id: str
    telemetry_source: str
    environment: str
    execution_mode: str
    # Domain classifies which runtime drives this run: Cloud scenarios mutate
    # AIOpsLab-managed Kubernetes namespaces; IoT scenarios drive the ITS simulator
    # directly and have no Kubernetes namespace/application concept at all.
    domain: str = "cloud"
    runtime_kind: str = "aiopslab"
    target_kind: str | None = None
    target_id: str | None = None
    # Cloud-only legacy identity. Nullable so IoT runs never need a fake namespace.
    application_id: str | None = None
    namespace: str | None = None
    affected_node_ids: list[str] = field(default_factory=list)
    # Snapshotted from the validated catalog at creation time so a later catalog
    # edit cannot silently change correlation behavior for an already-active run.
    expected_alert_names: list[str] = field(default_factory=list)
    # Scope used to enforce "one active run per scope": Cloud is
    # source/application/namespace, IoT is a single global simulator scope.
    scope_key: str = ""
    idempotency_key: str | None = None
    revision: int = 1
    hold_for_demo: bool = False
    demo_hold_seconds: int = DEFAULT_DEMO_HOLD_SECONDS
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
    fault_started_at: datetime | None = None
    recovery_started_at: datetime | None = None
    baseline_observation: dict[str, Any] | None = None
    current_observation: dict[str, Any] | None = None
    # Last two distinct recovery observations, kept with real measurement
    # timestamps so a worker restart does not lose recovery verification progress.
    recovery_observations: list[dict[str, Any]] = field(default_factory=list)
    baseline_alert_fingerprints: list[str] = field(default_factory=list)
    linked_alert_ids: list[str] = field(default_factory=list)
    progress_events: list[dict[str, Any]] = field(default_factory=list)
    prediction_evidence: dict[str, Any] | None = None
    actual_limit_crossed_at: datetime | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    claimed_at: datetime | None = None
    transitions: list[dict[str, str]] = field(default_factory=list)

    @classmethod
    def create(cls, *, now: datetime | None = None, **values: Any) -> "LabRun":
        timestamp = now or datetime.now(timezone.utc)
        domain = values.get("domain", "cloud")

        demo_hold_seconds = values.get("demo_hold_seconds", DEFAULT_DEMO_HOLD_SECONDS)
        if not (MIN_DEMO_HOLD_SECONDS <= demo_hold_seconds <= MAX_DEMO_HOLD_SECONDS):
            raise ValueError(
                f"demo_hold_seconds must be between {MIN_DEMO_HOLD_SECONDS} and "
                f"{MAX_DEMO_HOLD_SECONDS} seconds, got {demo_hold_seconds!r}"
            )

        if domain == "cloud":
            if values.get("application_id") is None or values.get("namespace") is None:
                raise ValueError("cloud runs require application_id and namespace")
            if not values.get("scope_key"):
                values["scope_key"] = (
                    f"{values.get('telemetry_source')}:{values.get('application_id')}:"
                    f"{values.get('namespace')}"
                )
        elif domain == "iot":
            if not values.get("scope_key"):
                values["scope_key"] = IOT_GLOBAL_SCOPE_KEY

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
        if state is LabRunState.AWAITING_DEMO_RECOVERY and self.recovery_requested:
            # A recovery request always wins over a later RCA completion: the worker
            # must move straight to RECOVERING instead of parking in the demo hold.
            raise InvalidLabRunTransition(
                "recovery was already requested; transition to RECOVERING instead of "
                "AWAITING_DEMO_RECOVERY"
            )
        allowed = _NEXT_STATES.get(self.state, set())
        if state not in allowed:
            raise InvalidLabRunTransition(f"cannot transition from {self.state.value} to {state.value}")
        self._set_state(state, now)

    def request_recovery(self) -> None:
        # OBSERVING/ALERT_DETECTED/RCA_RUNNING/AWAITING_MANUAL_RECOVERY/AWAITING_DEMO_RECOVERY
        # are only reachable after INJECTING_FAULT, so membership in this set already implies
        # a mutation attempt happened; no separate fault_injected/mutation_attempted check needed.
        if self.state not in _RECOVERY_REQUESTABLE_STATES:
            raise InvalidLabRunTransition(f"cannot request recovery from {self.state.value}")
        self.recovery_requested = True

    def fail(self, code: str, *, timed_out: bool = False, cancelled: bool = False) -> LabRunState:
        terminal = (
            LabRunState.CANCELLED if cancelled else LabRunState.TIMED_OUT if timed_out else LabRunState.FAILED
        )
        if self.fault_injected or self.mutation_attempted:
            # Never bypass cleanup by terminalizing a faulted run directly, and never
            # let a later cancellation overwrite an earlier failure's outcome -- the
            # first recorded pending terminal state (e.g. an RCA failure) always wins.
            if self.pending_terminal_state is None:
                self.failure_code = code
                self.pending_terminal_state = terminal
                self.recovery_status = RecoveryStatus.PENDING
            if self.state is not LabRunState.RECOVERING:
                self._set_state(LabRunState.RECOVERING)
            return self.pending_terminal_state
        self.failure_code = code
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
            "domain": self.domain,
            "runtime_kind": self.runtime_kind,
            "target_kind": self.target_kind,
            "target_id": self.target_id,
            "application_id": self.application_id,
            "namespace": self.namespace,
            "affected_node_ids": list(self.affected_node_ids),
            "expected_alert_names": list(self.expected_alert_names),
            "scope_key": self.scope_key,
            "idempotency_key": self.idempotency_key,
            "revision": self.revision,
            "hold_for_demo": self.hold_for_demo,
            "demo_hold_seconds": self.demo_hold_seconds,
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
            "fault_started_at": self.fault_started_at.isoformat() if self.fault_started_at else None,
            "recovery_started_at": self.recovery_started_at.isoformat() if self.recovery_started_at else None,
            "baseline_observation": self.baseline_observation,
            "current_observation": self.current_observation,
            "recovery_observations": list(self.recovery_observations),
            "baseline_alert_fingerprints": list(self.baseline_alert_fingerprints),
            "linked_alert_ids": list(self.linked_alert_ids),
            "progress_events": list(self.progress_events),
            "prediction_evidence": self.prediction_evidence,
            "actual_limit_crossed_at": self.actual_limit_crossed_at.isoformat() if self.actual_limit_crossed_at else None,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
            "transitions": list(self.transitions),
        }


_ACTIVE_STATE_VALUES_SQL = ", ".join(
    f"'{state.value}'" for state in LabRunState if state not in TERMINAL_STATES
)
_ACTIVE_SCOPE_WHERE_SQL = f"state IN ({_ACTIVE_STATE_VALUES_SQL})"
_CLOUD_REQUIRES_IDENTITY_SQL = (
    "domain <> 'cloud' OR (application_id IS NOT NULL AND namespace IS NOT NULL)"
)


@dataclass
class LabRunModel:
    id: str
    suite_id: str
    scenario_id: str
    domain: str = "cloud"
    runtime_kind: str = "aiopslab"
    target_kind: str | None = None
    target_id: str | None = None
    application_id: str | None = None
    problem_id: str = ""
    namespace: str | None = None
    affected_node_ids: list[str] = field(default_factory=list)
    expected_alert_names: list[str] = field(default_factory=list)
    scope_key: str = ""
    idempotency_key: str | None = None
    revision: int = 1
    hold_for_demo: bool = False
    demo_hold_seconds: int = DEFAULT_DEMO_HOLD_SECONDS
    telemetry_source: str = ""
    environment: str = ""
    execution_mode: str = ""
    baseline_timeout_seconds: int = 300
    alert_timeout_seconds: int = 300
    recovery_timeout_seconds: int = 300
    manual_investigation: bool = False
    manual_hold_seconds: int = DEFAULT_MANUAL_HOLD_SECONDS
    recovery_requested: bool = False
    state: str = "QUEUED"
    recovery_status: str = "NOT_REQUIRED"
    fault_injected: bool = False
    mutation_attempted: bool = False
    pending_terminal_state: str | None = None
    runtime_run_id: str | None = None
    runtime_session_id: str | None = None
    lease_name: str | None = None
    mutation_receipt_name: str | None = None
    target_generation: str | None = None
    alert_id: str | None = None
    rca_run_id: str | None = None
    failure_code: str | None = None
    fault_started_at: datetime | None = None
    recovery_started_at: datetime | None = None
    baseline_observation: dict[str, Any] | None = None
    current_observation: dict[str, Any] | None = None
    recovery_observations: list[dict[str, Any]] = field(default_factory=list)
    baseline_alert_fingerprints: list[str] = field(default_factory=list)
    linked_alert_ids: list[str] = field(default_factory=list)
    progress_events: list[dict[str, Any]] = field(default_factory=list)
    prediction_evidence: dict[str, Any] | None = None
    actual_limit_crossed_at: datetime | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    claimed_at: datetime | None = None
    transitions: list[dict[str, str]] = field(default_factory=list)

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
            "domain": run.domain, "runtime_kind": run.runtime_kind,
            "target_kind": run.target_kind, "target_id": run.target_id,
            "application_id": run.application_id, "problem_id": run.problem_id,
            "namespace": run.namespace,
            "affected_node_ids": list(run.affected_node_ids),
            "expected_alert_names": list(run.expected_alert_names),
            "scope_key": run.scope_key, "idempotency_key": run.idempotency_key,
            "revision": run.revision,
            "hold_for_demo": run.hold_for_demo, "demo_hold_seconds": run.demo_hold_seconds,
            "telemetry_source": run.telemetry_source,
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
            "fault_started_at": run.fault_started_at, "recovery_started_at": run.recovery_started_at,
            "baseline_observation": run.baseline_observation,
            "current_observation": run.current_observation,
            "recovery_observations": list(run.recovery_observations),
            "baseline_alert_fingerprints": list(run.baseline_alert_fingerprints),
            "linked_alert_ids": list(run.linked_alert_ids),
            "progress_events": list(run.progress_events),
            "prediction_evidence": run.prediction_evidence,
            "actual_limit_crossed_at": run.actual_limit_crossed_at,
            "created_at": run.created_at, "updated_at": run.updated_at,
            "claimed_at": run.claimed_at, "transitions": list(run.transitions),
        }

    def to_domain(self) -> LabRun:
        return LabRun(
            id=self.id, suite_id=self.suite_id, scenario_id=self.scenario_id,
            domain=self.domain, runtime_kind=self.runtime_kind,
            target_kind=self.target_kind, target_id=self.target_id,
            application_id=self.application_id, problem_id=self.problem_id,
            namespace=self.namespace, telemetry_source=self.telemetry_source,
            environment=self.environment, execution_mode=self.execution_mode,
            affected_node_ids=list(self.affected_node_ids or []),
            expected_alert_names=list(self.expected_alert_names or []),
            scope_key=self.scope_key, idempotency_key=self.idempotency_key,
            revision=self.revision,
            hold_for_demo=self.hold_for_demo, demo_hold_seconds=self.demo_hold_seconds,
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
            failure_code=self.failure_code,
            fault_started_at=self.fault_started_at, recovery_started_at=self.recovery_started_at,
            baseline_observation=self.baseline_observation,
            current_observation=self.current_observation,
            recovery_observations=list(self.recovery_observations or []),
            baseline_alert_fingerprints=list(self.baseline_alert_fingerprints or []),
            linked_alert_ids=list(self.linked_alert_ids or []),
            progress_events=list(self.progress_events or []),
            prediction_evidence=self.prediction_evidence,
            actual_limit_crossed_at=self.actual_limit_crossed_at,
            created_at=self.created_at, updated_at=self.updated_at,
            claimed_at=self.claimed_at, transitions=list(self.transitions or []),
        )

"""Strict immutable domain models for lab suites and scenarios."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import (
    AliasChoices,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)


IDENTIFIER_PATTERN = r"^[a-z][a-z0-9_]*(?:[.-][a-z0-9_]+)*$"
NonBlankString = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
IdentifierString = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, pattern=IDENTIFIER_PATTERN)
]
EnvironmentIdentifier = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=1,
        max_length=64,
        pattern=IDENTIFIER_PATTERN,
    ),
]


class FrozenModel(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", populate_by_name=True, strict=True)


class ScenarioPublicMetadata(FrozenModel):
    name: NonBlankString
    application: NonBlankString = Field(validation_alias=AliasChoices("application", "app"))
    problem_id: NonBlankString
    service: NonBlankString
    environment: EnvironmentIdentifier
    severity: Literal["critical", "warning", "info"]
    description: NonBlankString
    fault_type: IdentifierString
    phase: NonBlankString


class MetricObservation(FrozenModel):
    name: IdentifierString
    value: float = Field(allow_inf_nan=False)
    unit: NonBlankString | None = None


class LogObservation(FrozenModel):
    message: NonBlankString
    level: Literal["TRACE", "DEBUG", "INFO", "WARN", "ERROR", "FATAL"] | None = None


class FixtureObservations(FrozenModel):
    metrics: tuple[MetricObservation, ...] = ()
    logs: tuple[LogObservation, ...] = ()

    @field_validator("metrics", "logs", mode="before")
    @classmethod
    def observations_must_be_lists(cls, value: Any) -> Any:
        if not isinstance(value, (list, tuple)):
            raise ValueError("fixture observation collection must be a list or tuple")
        return tuple(value)


Domain = Literal["cloud", "iot"]
RuntimeKind = Literal["aiopslab", "its_simulator"]
TargetKind = Literal["application", "cabinet", "uplink", "device", "collector"]

_DOMAIN_RUNTIME_KINDS: dict[Domain, RuntimeKind] = {
    "cloud": "aiopslab",
    "iot": "its_simulator",
}


class TargetRef(FrozenModel):
    kind: TargetKind
    node_id: str | None = None
    device_type: str | None = None
    site_id: str | None = None
    metric: str | None = None

    @model_validator(mode="after")
    def device_target_requires_an_identifier(self) -> "TargetRef":
        if self.kind == "device" and self.node_id is None and self.device_type is None:
            raise ValueError(
                "device target_ref requires either node_id or device_type to be set"
            )
        return self


class ScenarioExplanation(FrozenModel):
    context: NonBlankString
    normal_behavior: NonBlankString
    injected_change: NonBlankString
    expected_sequence: tuple[NonBlankString, ...]
    evidence_to_watch: tuple[NonBlankString, ...]
    recovery_steps: tuple[NonBlankString, ...]
    success_criteria: tuple[NonBlankString, ...]


class CheckResult(FrozenModel):
    key: NonBlankString
    met: bool
    message: NonBlankString


class ReadinessResult(FrozenModel):
    ready: bool
    checks: tuple[CheckResult, ...]


class ObservedSample(FrozenModel):
    key: NonBlankString
    value: float | None = Field(default=None, allow_inf_nan=False)
    observed_at: datetime | None = None
    source: NonBlankString
    normal: bool | None = None


class ObservationSnapshot(FrozenModel):
    captured_at: datetime
    samples: tuple[ObservedSample, ...]
    complete: bool
    normal: bool


class RuntimeReceipt(FrozenModel):
    run_id: NonBlankString
    generation: NonBlankString
    phase: NonBlankString
    mutation_attempted: bool
    mutation_confirmed: bool
    recovery_confirmed: bool
    fault_started_at: datetime | None = None
    recovered_at: datetime | None = None
    sim_seconds: float | None = Field(default=None, allow_inf_nan=False)
    failure_code: NonBlankString | None = None


class PredictionRef(FrozenModel):
    monitor_id: str | None = None
    algorithm: Literal["robust_linear", "predict_linear"]
    limit: float = Field(allow_inf_nan=False)
    horizon_seconds: int = Field(gt=0)


class PredictionEvidence(FrozenModel):
    algorithm: Literal["robust_linear", "predict_linear"]
    monitor_id: str | None = None
    config_version: str | None = None
    model_version: str | None = None
    entity_id: str | None = None
    evaluated_at: datetime | None = None
    data_status: str | None = None
    quality_reason: str | None = None
    observed: float | None = Field(default=None, allow_inf_nan=False)
    limit: float = Field(allow_inf_nan=False)
    slope_per_second: float | None = Field(default=None, allow_inf_nan=False)
    central_eta_seconds: float | None = Field(default=None, allow_inf_nan=False)
    bound_eta_seconds: float | None = Field(default=None, allow_inf_nan=False)
    prediction_at_horizon: float | None = Field(default=None, allow_inf_nan=False)
    prediction_lower: float | None = Field(default=None, allow_inf_nan=False)
    prediction_upper: float | None = Field(default=None, allow_inf_nan=False)
    hindcast_origin_count: int | None = None
    hindcast_error_q90: float | None = Field(default=None, allow_inf_nan=False)
    evidence_ref: str | None = None


class ProgressEvent(FrozenModel):
    key: NonBlankString
    status: Literal["pending", "observed", "failed", "insufficient_data"]
    at: datetime | None = None
    explanation: NonBlankString
    evidence_refs: tuple[NonBlankString, ...]


class LabScenario(FrozenModel):
    suite_id: IdentifierString
    scenario_id: IdentifierString
    public_metadata: ScenarioPublicMetadata
    execution_mode: Literal["fixture", "telemetry"]
    signal_family: IdentifierString
    log_type: IdentifierString | None = None
    fixture_observations: FixtureObservations = Field(
        default_factory=FixtureObservations, exclude=True
    )
    expected_root_cause: NonBlankString = Field(exclude=True, repr=False)
    application_id: IdentifierString | None = None
    baseline_timeout_seconds: int = Field(default=300, ge=10, le=3600)
    alert_timeout_seconds: int = Field(default=300, ge=10, le=3600)
    recovery_timeout_seconds: int = Field(default=300, ge=10, le=3600)
    domain: Domain = "cloud"
    runtime_kind: RuntimeKind = "aiopslab"
    target_ref: TargetRef | None = None
    explanation: ScenarioExplanation | None = None
    expected_alert_names: tuple[IdentifierString, ...] = ()
    simulator_scenario: IdentifierString | None = None
    prediction_ref: PredictionRef | None = None

    @model_validator(mode="after")
    def fixture_mode_requires_observations(self) -> "LabScenario":
        if self.execution_mode == "fixture" and not (
            self.fixture_observations.metrics or self.fixture_observations.logs
        ):
            raise ValueError("fixture mode requires non-empty fixture_observations")
        if self.fixture_observations.logs and self.log_type is None:
            raise ValueError("log_type is required when fixture log observations are configured")
        return self

    @model_validator(mode="after")
    def domain_must_match_runtime_kind(self) -> "LabScenario":
        expected_runtime_kind = _DOMAIN_RUNTIME_KINDS[self.domain]
        if self.runtime_kind != expected_runtime_kind:
            raise ValueError(
                f"domain {self.domain!r} requires runtime_kind {expected_runtime_kind!r}, "
                f"got {self.runtime_kind!r}"
            )
        return self

    @model_validator(mode="after")
    def cloud_telemetry_requires_application_id(self) -> "LabScenario":
        if (
            self.domain == "cloud"
            and self.execution_mode == "telemetry"
            and self.application_id is None
        ):
            raise ValueError("cloud telemetry scenarios require application_id")
        return self

    @model_validator(mode="after")
    def iot_telemetry_requires_simulator_dispatch(self) -> "LabScenario":
        if self.domain == "iot" and self.execution_mode == "telemetry":
            if self.target_ref is None:
                raise ValueError("iot telemetry scenarios require target_ref")
            if self.simulator_scenario is None:
                raise ValueError("iot telemetry scenarios require simulator_scenario")
            if not self.expected_alert_names:
                raise ValueError(
                    "iot telemetry scenarios require a non-empty expected_alert_names"
                )
        return self

    def to_public_dict(self) -> dict[str, Any]:
        """Return a detached JSON-compatible DTO with all private data omitted."""
        return self.model_dump(mode="json")


class LabSuite(FrozenModel):
    suite_id: IdentifierString
    name: NonBlankString
    description: NonBlankString
    scenarios: tuple[LabScenario, ...]

    def to_public_dict(self) -> dict[str, Any]:
        suite_domain = self.scenarios[0].domain if self.scenarios else "cloud"
        return {
            "suite_id": self.suite_id,
            "name": self.name,
            "description": self.description,
            "scenario_count": len(self.scenarios),
            "domain": suite_domain,
        }

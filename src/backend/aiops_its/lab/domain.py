"""Strict immutable domain models for lab suites and scenarios."""

from __future__ import annotations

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

    @model_validator(mode="after")
    def fixture_mode_requires_observations(self) -> "LabScenario":
        if self.execution_mode == "fixture" and not (
            self.fixture_observations.metrics or self.fixture_observations.logs
        ):
            raise ValueError("fixture mode requires non-empty fixture_observations")
        if self.fixture_observations.logs and self.log_type is None:
            raise ValueError("log_type is required when fixture log observations are configured")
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
        return {
            "suite_id": self.suite_id,
            "name": self.name,
            "description": self.description,
            "scenario_count": len(self.scenarios),
        }

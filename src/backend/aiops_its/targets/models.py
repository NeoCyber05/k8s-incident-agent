"""Immutable domain models for Operational Target Context."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from pydantic import AnyHttpUrl, BaseModel, ConfigDict, Field


class TargetNotFoundError(KeyError):
    """The requested operational target was not found."""


class OperationalTargetNotFound(TargetNotFoundError):
    """Alias for TargetNotFoundError matching spec naming."""


class TargetEndpoint(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    name: str = Field(min_length=1)
    port: int = Field(ge=1, le=65535)
    gateway_port: int | None = Field(default=None, ge=1, le=65535)
    ready: bool = True
    url: str | None = None


class TraceEndpointRef(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    backend: Literal["jaeger"]
    url: AnyHttpUrl


class TelemetrySourceRef(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    source_id: str = Field(min_length=1)
    prometheus_url: AnyHttpUrl
    loki_url: AnyHttpUrl
    alertmanager_url: AnyHttpUrl
    cluster: str = "kind-kind"
    trace_endpoint: TraceEndpointRef | None = None


class TargetWorkloadSummary(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    name: str = Field(min_length=1)
    ready: bool = True


class OperationalTargetSummary(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    target_id: str
    application_id: str
    namespace: str
    observed_state: str
    observed_at: datetime


class OperationalTargetContext(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    target_id: str
    application_id: str
    cluster: str
    namespace: str
    frontend_url: AnyHttpUrl
    telemetry_source_id: str
    service_ids: tuple[str, ...]
    observed_state: str
    observed_at: datetime
    target_generation: str
    allowed_operations: frozenset[str]
    workloads: tuple[TargetWorkloadSummary, ...] = ()
    endpoints: tuple[TargetEndpoint, ...] = ()
    telemetry_source: TelemetrySourceRef | None = None
    trace_endpoint: TraceEndpointRef | None = None

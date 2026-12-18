"""Validated application and telemetry-source catalogue for real lab runs."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Annotated, Any, Literal

import yaml
from pydantic import AnyHttpUrl, BaseModel, ConfigDict, Field, StringConstraints, ValidationError, field_validator


IDENTIFIER_PATTERN = r"^[a-z][a-z0-9_]*(?:[.-][a-z0-9_]+)*$"
KUBERNETES_NAMESPACE_PATTERN = r"^[a-z0-9](?:[-a-z0-9]*[a-z0-9])?$"
NonBlankString = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
IdentifierString = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=128, pattern=IDENTIFIER_PATTERN),
]
KubernetesNamespace = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=1,
        max_length=63,
        pattern=KUBERNETES_NAMESPACE_PATTERN,
    ),
]
PrometheusMetricName = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=1,
        max_length=256,
        pattern=r"^[a-zA-Z_:][a-zA-Z0-9_:]*$",
    ),
]


class ApplicationCatalogConfigurationError(ValueError):
    """Application or telemetry-source configuration is invalid."""


class ApplicationNotFoundError(KeyError):
    """The requested application is not registered."""


class TelemetrySourceNotFoundError(KeyError):
    """The requested telemetry source is not registered."""


class _UniqueKeySafeLoader(yaml.SafeLoader):
    def construct_mapping(self, node: yaml.MappingNode, deep: bool = False) -> dict[Any, Any]:
        seen: set[Any] = set()
        for key_node, _ in node.value:
            key = self.construct_object(key_node, deep=deep)
            if key in seen:
                raise yaml.constructor.ConstructorError(
                    "while constructing a mapping",
                    node.start_mark,
                    f"duplicate YAML key {key!r}",
                    key_node.start_mark,
                )
            seen.add(key)
        return super().construct_mapping(node, deep=deep)


class FrozenModel(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)


class TraceEndpoint(FrozenModel):
    backend: Literal["tempo"]
    url: AnyHttpUrl
    application_id: IdentifierString
    environment: IdentifierString



class FrozenTraceEndpointMap(dict[str, TraceEndpoint]):
    """Dict-compatible immutable copy of namespace-scoped trace endpoints."""

    def _immutable(self, *args: object, **kwargs: object) -> None:
        raise TypeError("trace_endpoints is immutable")

    __setitem__ = _immutable
    __delitem__ = _immutable
    clear = _immutable
    pop = _immutable
    popitem = _immutable
    setdefault = _immutable
    update = _immutable
    __ior__ = _immutable


class TelemetrySource(FrozenModel):
    source_id: IdentifierString
    prometheus_url: AnyHttpUrl
    alertmanager_url: AnyHttpUrl
    loki_url: AnyHttpUrl
    cluster: IdentifierString = "kind-kind"
    trace_endpoints: dict[KubernetesNamespace, TraceEndpoint] = Field(default_factory=dict)

    @field_validator("trace_endpoints")
    @classmethod
    def freeze_trace_endpoints(cls, value: dict[str, TraceEndpoint]) -> dict[str, TraceEndpoint]:
        return FrozenTraceEndpointMap(value)

    @property
    def url(self) -> AnyHttpUrl:
        return self.prometheus_url


class BaselineTraffic(FrozenModel):
    enabled: bool = True
    requests_per_second: int = Field(ge=1, le=100)
    readiness_success_ratio: float = Field(gt=0, le=1)


class HealthPolicy(FrozenModel):
    telemetry_freshness_seconds: int = Field(ge=15, le=600)
    required_workloads: tuple[IdentifierString, ...]
    required_services: tuple[IdentifierString, ...]

    @field_validator("required_workloads", "required_services", mode="before")
    @classmethod
    def collections_must_not_be_empty(cls, value: Any) -> Any:
        if value is None or not isinstance(value, (list, tuple)) or not value:
            raise ValueError("must be a non-empty list or tuple")
        return tuple(value)


class FrontendEndpoint(FrozenModel):
    service: IdentifierString
    port: int = Field(ge=1, le=65535)
    gateway_port: int = Field(ge=30000, le=32767)


class ApplicationService(FrozenModel):
    service_id: IdentifierString
    aliases: tuple[IdentifierString, ...] = ()

    @field_validator("aliases", mode="before")
    @classmethod
    def aliases_must_be_a_collection(cls, value: Any) -> Any:
        if value is None:
            return ()
        if not isinstance(value, (list, tuple)):
            raise ValueError("aliases must be a list or tuple")
        return tuple(value)


class CanonicalSignals(FrozenModel):
    traffic: PrometheusMetricName
    errors: PrometheusMetricName
    latency_p95: PrometheusMetricName
    saturation: PrometheusMetricName


class SloPolicy(FrozenModel):
    """Per-application objectives evaluated from canonical Prometheus signals."""

    availability_objective: float = Field(default=0.99, gt=0.5, lt=1)
    latency_objective: float = Field(default=0.95, gt=0.5, lt=1)
    latency_p95_ms: int = Field(default=500, ge=1, le=60_000)
    compliance_window: Literal["1h", "24h", "7d"] = "24h"


class LabApplication(FrozenModel):
    application_id: IdentifierString
    display_name: NonBlankString
    runtime: Literal["aiopslab_kubernetes"]
    enabled: bool = True
    cluster: IdentifierString = "kind-kind"
    namespace: KubernetesNamespace
    reconcile_interval_seconds: int = Field(ge=5, le=3600, default=30)
    telemetry_source: IdentifierString
    frontend: FrontendEndpoint
    baseline_traffic: BaselineTraffic
    health: HealthPolicy
    services: tuple[ApplicationService, ...]
    signals: CanonicalSignals
    log_type: IdentifierString
    slo: SloPolicy = SloPolicy()

    @field_validator("services", mode="before")
    @classmethod
    def services_must_be_a_collection(cls, value: Any) -> Any:
        if not isinstance(value, (list, tuple)) or not value:
            raise ValueError("services must be a non-empty list or tuple")
        return tuple(value)

    @field_validator("services")
    @classmethod
    def service_ids_must_be_unique(
        cls,
        value: tuple[ApplicationService, ...],
    ) -> tuple[ApplicationService, ...]:
        ids = [service.service_id for service in value]
        if len(ids) != len(set(ids)):
            raise ValueError("service_id values must be unique within an application")
        return value

    def to_public_dict(self) -> dict[str, Any]:
        return self.model_dump(mode="json")



def _load_yaml(path: Path) -> Any:
    try:
        with path.open("r", encoding="utf-8") as stream:
            return yaml.load(stream, Loader=_UniqueKeySafeLoader)
    except (OSError, yaml.YAMLError) as exc:
        raise ApplicationCatalogConfigurationError(f"{path}: {exc}") from exc


class TelemetrySourceCatalog:
    def __init__(self, sources: tuple[TelemetrySource, ...]) -> None:
        self._sources = sources
        self._source_by_id = {source.source_id: source for source in sources}

    @classmethod
    def from_file(cls, path: str | Path) -> "TelemetrySourceCatalog":
        source_path = Path(path)
        document = _load_yaml(source_path)
        if not isinstance(document, Mapping) or not isinstance(document.get("sources"), list):
            raise ApplicationCatalogConfigurationError(
                f"{source_path}: telemetry source document must contain a sources list"
            )
        sources: list[TelemetrySource] = []
        source_ids: set[str] = set()
        for index, raw_source in enumerate(document["sources"]):
            try:
                source = TelemetrySource.model_validate(raw_source)
            except ValidationError as exc:
                raise ApplicationCatalogConfigurationError(
                    f"{source_path}: invalid sources.{index}: {exc}"
                ) from exc
            if source.source_id in source_ids:
                raise ApplicationCatalogConfigurationError(
                    f"{source_path}: duplicate source_id {source.source_id!r}"
                )
            source_ids.add(source.source_id)
            sources.append(source)
        return cls(tuple(sorted(sources, key=lambda source: source.source_id)))

    def get(self, source_id: str) -> TelemetrySource:
        source = self._source_by_id.get(source_id)
        if source is None:
            raise TelemetrySourceNotFoundError(f"telemetry source {source_id!r} was not found")
        return source

    def list_sources(self) -> tuple[TelemetrySource, ...]:
        return self._sources


class ApplicationCatalog:
    def __init__(
        self,
        applications: tuple[LabApplication, ...],
        telemetry_sources: TelemetrySourceCatalog,
    ) -> None:
        self._applications = applications
        self._application_by_id = {
            application.application_id: application for application in applications
        }
        self.telemetry_sources = telemetry_sources

    @classmethod
    def from_directory(
        cls,
        path: str | Path,
        telemetry_sources_path: str | Path,
    ) -> "ApplicationCatalog":
        directory = Path(path)
        if not directory.is_dir():
            raise ApplicationCatalogConfigurationError(
                f"{directory}: application directory does not exist"
            )
        telemetry_sources = TelemetrySourceCatalog.from_file(telemetry_sources_path)
        files = sorted((*directory.glob("*.yaml"), *directory.glob("*.yml")))
        applications: list[LabApplication] = []
        application_ids: set[str] = set()
        namespaces: set[str] = set()
        gateway_ports: set[int] = set()
        for application_path in files:
            document = _load_yaml(application_path)
            if not isinstance(document, Mapping):
                raise ApplicationCatalogConfigurationError(
                    f"{application_path}: application document must be a mapping"
                )
            try:
                application = LabApplication.model_validate(document)
            except ValidationError as exc:
                raise ApplicationCatalogConfigurationError(
                    f"{application_path}: invalid application: {exc}"
                ) from exc
            if application.application_id in application_ids:
                raise ApplicationCatalogConfigurationError(
                    f"{application_path}: duplicate application_id {application.application_id!r}"
                )
            if application.namespace in namespaces:
                raise ApplicationCatalogConfigurationError(
                    f"{application_path}: duplicate namespace {application.namespace!r}"
                )
            if application.frontend.gateway_port in gateway_ports:
                raise ApplicationCatalogConfigurationError(
                    f"{application_path}: duplicate gateway_port {application.frontend.gateway_port!r}"
                )
            try:
                telemetry_sources.get(application.telemetry_source)
            except TelemetrySourceNotFoundError as exc:
                raise ApplicationCatalogConfigurationError(
                    f"{application_path}: unknown telemetry source {application.telemetry_source!r}"
                ) from exc
            application_ids.add(application.application_id)
            namespaces.add(application.namespace)
            gateway_ports.add(application.frontend.gateway_port)
            applications.append(application)
        return cls(
            tuple(sorted(applications, key=lambda application: application.application_id)),
            telemetry_sources,
        )

    def get(self, application_id: str) -> LabApplication:
        application = self._application_by_id.get(application_id)
        if application is None:
            raise ApplicationNotFoundError(f"application {application_id!r} was not found")
        return application

    def list_applications(self) -> tuple[LabApplication, ...]:
        return self._applications


def default_lab_applications_path() -> Path:
    from k8s_incident_agent.platform_kernel.config import settings

    if settings.LAB_APPLICATIONS_PATH and settings.LAB_APPLICATIONS_PATH.strip():
        return Path(settings.LAB_APPLICATIONS_PATH)
    return Path(__file__).resolve().parents[4] / "config" / "lab" / "applications"


def default_telemetry_sources_path() -> Path:
    from k8s_incident_agent.platform_kernel.config import settings

    if settings.TELEMETRY_SOURCES_PATH and settings.TELEMETRY_SOURCES_PATH.strip():
        return Path(settings.TELEMETRY_SOURCES_PATH)
    return Path(__file__).resolve().parents[4] / "config" / "lab" / "telemetry_sources.yaml"


def load_configured_application_catalog() -> ApplicationCatalog:
    return ApplicationCatalog.from_directory(
        default_lab_applications_path(),
        default_telemetry_sources_path(),
    )

"""Configuration-driven application, service and signal metadata.

The registry deliberately contains identity and policy, not deployment logic.
It lets evidence collection work across applications with different service
names, workload labels and log formats without putting those names in graph
code or alert-name branches.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
import re
from typing import Any, Optional

import yaml

from k8s_incident_agent.platform_kernel.config import settings


class ServiceRegistryConfigurationError(ValueError):
    """Raised when service or signal configuration is invalid."""


def _text(value: Any, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ServiceRegistryConfigurationError(f"{field_name} must be a non-empty string")
    return value.strip()


def _string_list(value: Any, field_name: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        return (_text(value, field_name),)
    if not isinstance(value, (list, tuple)):
        raise ServiceRegistryConfigurationError(f"{field_name} must be a list of strings")
    result: list[str] = []
    for item in value:
        result.append(_text(item, field_name))
    return tuple(dict.fromkeys(result))


def _mapping(value: Any, field_name: str) -> dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise ServiceRegistryConfigurationError(f"{field_name} must be a mapping")
    return {str(key): child for key, child in value.items()}


def _safe_id(value: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_.-]", "_", value.strip())
    return re.sub(r"_+", "_", cleaned).strip("_") or "unknown-service"


_METRIC_TEMPLATE_ID_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_METRIC_PLACEHOLDER_RE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")
_METRIC_QUERY_PARAMS = frozenset(
    {"service", "environment", "application", "host", "region", "metric_key"}
)


@dataclass(frozen=True)
class MetricQueryRegistry:
    """Validated PromQL intent registry.

    PromQL expressions are configuration-owned. Runtime labels are sanitized
    before interpolation and unknown intent IDs use an explicit generic query,
    keeping service names and metric syntax out of agent/collector branches.
    """

    queries: dict[str, str]
    default_metric_query: str = "generic_request_rate"

    def __post_init__(self) -> None:
        normalized: dict[str, str] = {}
        for template_id, expression in dict(self.queries).items():
            if not isinstance(template_id, str) or not _METRIC_TEMPLATE_ID_RE.fullmatch(template_id):
                raise ServiceRegistryConfigurationError(
                    f"metric query id {template_id!r} must be a safe identifier"
                )
            if not isinstance(expression, str) or not expression.strip():
                raise ServiceRegistryConfigurationError(
                    f"metric query {template_id!r} must be a non-empty expression"
                )
            placeholders = set(_METRIC_PLACEHOLDER_RE.findall(expression))
            unknown = placeholders - _METRIC_QUERY_PARAMS
            if unknown:
                raise ServiceRegistryConfigurationError(
                    f"metric query {template_id!r} uses unsupported placeholders: {sorted(unknown)}"
                )
            normalized[template_id] = expression.strip()
        if not normalized:
            raise ServiceRegistryConfigurationError("at least one metric query is required")
        if self.default_metric_query not in normalized:
            raise ServiceRegistryConfigurationError(
                f"default metric query {self.default_metric_query!r} is not defined"
            )
        object.__setattr__(self, "queries", normalized)

    def render(
        self,
        template_id: str,
        params: Optional[Mapping[str, Any]] = None,
    ) -> tuple[str, str, bool]:
        requested = str(template_id or "").strip()
        resolved = requested if requested in self.queries else self.default_metric_query
        fallback = resolved != requested
        values = dict(params or {})
        expression = self.queries[resolved]
        for placeholder in _METRIC_PLACEHOLDER_RE.findall(expression):
            value = _safe_id(str(values.get(placeholder) or f"unknown-{placeholder}"))
            expression = expression.replace("{" + placeholder + "}", value)
        return expression, resolved, fallback


@dataclass(frozen=True)
class LogBinding:
    profile: str
    templates: tuple[str, ...] = ()
    matcher: dict[str, str] = field(default_factory=dict)
    priority: int = 0
    profile_version: str = "1"

    def matches(self, labels: Mapping[str, Any]) -> bool:
        return all(str(labels.get(key, "")) == expected for key, expected in self.matcher.items())


@dataclass(frozen=True)
class ServiceDescriptor:
    service_id: str
    aliases: tuple[str, ...] = ()
    kind: str = "unknown"
    owners: tuple[str, ...] = ()
    dependencies: tuple[str, ...] = ()
    log_bindings: tuple[LogBinding, ...] = ()
    metric_bindings: dict[str, tuple[str, ...]] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)

    def matches(self, value: str) -> bool:
        candidate = value.casefold()
        return candidate == self.service_id.casefold() or candidate in {
            alias.casefold() for alias in self.aliases
        }


@dataclass(frozen=True)
class ApplicationDescriptor:
    application_id: str
    display_name: str
    description: str = ""
    operations: tuple[str, ...] = ()
    namespaces: tuple[str, ...] = ()
    services: tuple[ServiceDescriptor, ...] = ()
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ServiceContext:
    application_id: str
    service_id: str
    environment: str
    kind: str
    dependencies: tuple[str, ...] = ()
    log_bindings: tuple[LogBinding, ...] = ()
    metric_bindings: dict[str, tuple[str, ...]] = field(default_factory=dict)
    resolved: bool = False
    resolution_rule: str = "unknown"
    resolution_confidence: float = 0.0
    metadata: dict[str, Any] = field(default_factory=dict)

    def selected_log_bindings(self, labels: Optional[Mapping[str, Any]] = None) -> tuple[LogBinding, ...]:
        labels = labels or {}
        # A specific workload binding takes precedence over unqualified
        # defaults. Empty matchers are fallback bindings, not universal
        # matches that should duplicate every workload result.
        matched = [
            binding
            for binding in self.log_bindings
            if binding.matcher and binding.matches(labels)
        ]
        candidates = matched or [binding for binding in self.log_bindings if not binding.matcher]
        candidates.sort(key=lambda binding: (-binding.priority, binding.profile, binding.templates))
        seen: set[tuple[str, tuple[str, ...], str]] = set()
        result: list[LogBinding] = []
        for binding in candidates:
            key = (binding.profile, binding.templates, binding.profile_version)
            if key not in seen:
                seen.add(key)
                result.append(binding)
        return tuple(result)

    def metric_templates_for(
        self,
        signal_family: str,
        defaults: tuple[str, ...] = (),
    ) -> tuple[str, ...]:
        """Return service-specific metric intents, falling back to the signal plan."""
        return tuple(
            self.metric_bindings.get(signal_family)
            or self.metric_bindings.get("generic")
            or defaults
        )


@dataclass(frozen=True)
class ServiceRegistry:
    applications: dict[str, ApplicationDescriptor]
    default_log_profiles: tuple[str, ...] = ("raw_text",)

    def resolve(
        self,
        service_id: str,
        environment: str = "development",
        labels: Optional[Mapping[str, Any]] = None,
    ) -> ServiceContext:
        labels = labels or {}
        service_text = str(service_id or "").strip()
        namespace = str(labels.get("namespace") or labels.get("kubernetes_namespace") or "").strip()

        # Prefer the namespace-matching application when service identifiers
        # are reused across benchmark applications or environments.
        applications = list(self.applications.values())
        if namespace:
            applications.sort(
                key=lambda application: 0 if namespace in application.namespaces else 1
            )

        for application in applications:
            for descriptor in application.services:
                if descriptor.matches(service_text):
                    return ServiceContext(
                        application_id=application.application_id,
                        service_id=descriptor.service_id,
                        environment=environment,
                        kind=descriptor.kind,
                        dependencies=descriptor.dependencies,
                        log_bindings=descriptor.log_bindings,
                        metric_bindings=descriptor.metric_bindings,
                        resolved=True,
                        resolution_rule="service_id_or_alias",
                        resolution_confidence=1.0,
                        metadata={"display_name": application.display_name},
                    )

        # AIOpsLab and Kubernetes often expose dynamically discovered service
        # names. Preserve their application identity from namespace metadata,
        # while keeping the discovered service as a stable logical identifier.
        if namespace:
            for application in applications:
                if namespace in application.namespaces:
                    return ServiceContext(
                        application_id=application.application_id,
                        service_id=_safe_id(service_text),
                        environment=environment,
                        kind="discovered",
                        resolved=True,
                        resolution_rule="namespace_discovery",
                        resolution_confidence=0.7,
                        metadata={"namespace": namespace, "display_name": application.display_name},
                    )

        return ServiceContext(
            application_id="unknown-application",
            service_id=_safe_id(service_text),
            environment=environment,
            kind="unknown",
            resolved=False,
            resolution_rule="unknown_service",
            resolution_confidence=0.0,
        )


@dataclass(frozen=True)
class SignalPlan:
    family: str
    metric_templates: tuple[str, ...] = ()
    log_templates: tuple[str, ...] = ()
    trace_templates: tuple[str, ...] = ()
    dependency_depth: int = 0


@dataclass(frozen=True)
class SignalFamilyRegistry:
    plans: dict[str, SignalPlan]
    alert_aliases: dict[str, str] = field(default_factory=dict)
    default_family: str = "generic"

    def resolve_family(self, signal_family: Optional[str], alert_name: Optional[str] = None) -> str:
        requested = str(signal_family or "").strip()
        if requested and requested in self.plans:
            return requested
        alert_key = str(alert_name or "").strip()
        if alert_key and alert_key in self.alert_aliases:
            return self.alert_aliases[alert_key]
        if self.default_family in self.plans:
            return self.default_family
        return next(iter(self.plans), self.default_family)

    def plan_for(self, signal_family: Optional[str], alert_name: Optional[str] = None) -> SignalPlan:
        family = self.resolve_family(signal_family, alert_name)
        return self.plans.get(family, SignalPlan(family=family))


def _parse_log_binding(raw: Any, field_name: str, default_priority: int = 0) -> LogBinding:
    if isinstance(raw, str):
        profile_text = _text(raw, field_name)
        profile, separator, version = profile_text.partition("@")
        return LogBinding(
            profile=_text(profile, field_name),
            priority=default_priority,
            profile_version=(version.strip() if separator and version.strip() else "1"),
        )
    data = _mapping(raw, field_name)
    profile = data.get("profile", data.get("log_type"))
    profile_version = str(data.get("version", "1")).strip() or "1"
    if isinstance(profile, str) and "@" in profile:
        profile, profile_version = profile.split("@", 1)
        profile_version = profile_version.strip() or "1"
    return LogBinding(
        profile=_text(profile, f"{field_name}.profile"),
        templates=_string_list(data.get("templates"), f"{field_name}.templates"),
        matcher={str(key): _text(value, f"{field_name}.match.{key}") for key, value in _mapping(data.get("match"), f"{field_name}.match").items()},
        priority=int(data.get("priority", default_priority)),
        profile_version=profile_version,
    )


def _parse_service(service_id: str, raw: Any) -> ServiceDescriptor:
    data = _mapping(raw, f"service {service_id}")
    bindings: list[LogBinding] = []
    workloads = data.get("workloads", [])
    if workloads is not None:
        if not isinstance(workloads, list):
            raise ServiceRegistryConfigurationError(f"service {service_id}.workloads must be a list")
        for index, workload in enumerate(workloads):
            workload_data = _mapping(workload, f"service {service_id}.workloads[{index}]")
            match = _mapping(workload_data.get("match"), f"service {service_id}.workloads[{index}].match")
            telemetry = _mapping(workload_data.get("telemetry"), f"service {service_id}.workloads[{index}].telemetry")
            logs = telemetry.get("logs", workload_data.get("logs", []))
            if isinstance(logs, Mapping):
                logs = [logs]
            if not isinstance(logs, list):
                raise ServiceRegistryConfigurationError(f"service {service_id}.workloads[{index}].logs must be a list")
            for log_index, item in enumerate(logs):
                binding = _parse_log_binding(item, f"service {service_id}.workloads[{index}].logs[{log_index}]")
                bindings.append(
                    LogBinding(
                        binding.profile,
                        binding.templates,
                        {**match, **binding.matcher},
                        binding.priority,
                        binding.profile_version,
                    )
                )

    direct_logs = data.get("log_profiles", data.get("logs"))
    if direct_logs is not None:
        if isinstance(direct_logs, Mapping):
            direct_logs = [direct_logs]
        if not isinstance(direct_logs, list):
            raise ServiceRegistryConfigurationError(f"service {service_id}.log_profiles must be a list")
        for index, item in enumerate(direct_logs):
            bindings.append(_parse_log_binding(item, f"service {service_id}.log_profiles[{index}]", -1))

    raw_metrics = data.get("metric_templates", data.get("metrics", {}))
    if raw_metrics is None:
        raw_metrics = {}
    if not isinstance(raw_metrics, Mapping):
        raise ServiceRegistryConfigurationError(
            f"service {service_id}.metrics must map signal families to template ids"
        )
    metric_bindings = {
        str(family): _string_list(template_ids, f"service {service_id}.metrics.{family}")
        for family, template_ids in raw_metrics.items()
    }

    return ServiceDescriptor(
        service_id=_text(service_id, "service_id"),
        aliases=_string_list(data.get("aliases"), f"service {service_id}.aliases"),
        kind=str(data.get("kind", "unknown")),
        owners=_string_list(data.get("owners"), f"service {service_id}.owners"),
        dependencies=_string_list(data.get("dependencies"), f"service {service_id}.dependencies"),
        log_bindings=tuple(bindings),
        metric_bindings=metric_bindings,
        metadata={key: value for key, value in data.items() if key not in {"aliases", "kind", "owners", "dependencies", "workloads", "log_profiles", "logs", "metrics", "metric_templates"}},
    )


def load_service_registry(path: str | Path) -> ServiceRegistry:
    registry_path = Path(path)
    try:
        with registry_path.open("r", encoding="utf-8") as stream:
            document = yaml.safe_load(stream) or {}
    except (OSError, yaml.YAMLError) as exc:
        raise ServiceRegistryConfigurationError(f"Invalid service registry {registry_path}: {exc}") from exc

    root = _mapping(document, "root")
    raw_apps = root.get("applications", {})
    if not isinstance(raw_apps, Mapping):
        raise ServiceRegistryConfigurationError("applications must be a mapping")
    applications: dict[str, ApplicationDescriptor] = {}
    for app_id, raw_app in raw_apps.items():
        app_data = _mapping(raw_app, f"application {app_id}")
        envs = _mapping(app_data.get("environments"), f"application {app_id}.environments")
        namespaces: list[str] = []
        for env_data in envs.values():
            namespaces.extend(_string_list(_mapping(env_data, "environment").get("namespaces"), "namespaces"))
        raw_services = app_data.get("services", {})
        if not isinstance(raw_services, Mapping):
            raise ServiceRegistryConfigurationError(f"application {app_id}.services must be a mapping")
        services = tuple(_parse_service(str(service_id), raw_service) for service_id, raw_service in raw_services.items())
        applications[str(app_id)] = ApplicationDescriptor(
            application_id=_text(str(app_id), "application_id"),
            display_name=str(app_data.get("display_name", app_id)),
            description=str(app_data.get("description", "")),
            operations=_string_list(app_data.get("operations", app_data.get("supported_operations")), f"application {app_id}.operations"),
            namespaces=tuple(dict.fromkeys(namespaces)),
            services=services,
            metadata={key: value for key, value in app_data.items() if key not in {"display_name", "description", "operations", "supported_operations", "environments", "services"}},
        )

    defaults = _string_list(root.get("default_log_profiles"), "default_log_profiles") or ("raw_text",)
    return ServiceRegistry(applications=applications, default_log_profiles=defaults)


def load_signal_families(path: str | Path) -> SignalFamilyRegistry:
    registry_path = Path(path)
    try:
        with registry_path.open("r", encoding="utf-8") as stream:
            document = yaml.safe_load(stream) or {}
    except (OSError, yaml.YAMLError) as exc:
        raise ServiceRegistryConfigurationError(f"Invalid signal registry {registry_path}: {exc}") from exc

    root = _mapping(document, "root")
    raw_plans = root.get("signal_families", {})
    if not isinstance(raw_plans, Mapping):
        raise ServiceRegistryConfigurationError("signal_families must be a mapping")
    plans: dict[str, SignalPlan] = {}
    aliases: dict[str, str] = {}
    for family, raw_plan in raw_plans.items():
        data = _mapping(raw_plan, f"signal family {family}")
        family_name = _text(str(family), "signal family")
        plans[family_name] = SignalPlan(
            family=family_name,
            metric_templates=_string_list(data.get("metric_templates", data.get("metrics")), f"signal family {family}.metric_templates"),
            log_templates=_string_list(data.get("log_templates", data.get("logs")), f"signal family {family}.log_templates"),
            trace_templates=_string_list(data.get("trace_templates", data.get("traces")), f"signal family {family}.trace_templates"),
            dependency_depth=max(0, int(data.get("dependency_depth", 0))),
        )
        for alert_name in _string_list(data.get("alerts", data.get("alert_names")), f"signal family {family}.alerts"):
            aliases[alert_name] = family_name
    default_family = str(root.get("default_signal_family", "generic"))
    return SignalFamilyRegistry(plans=plans, alert_aliases=aliases, default_family=default_family)


def load_metric_queries(path: str | Path) -> MetricQueryRegistry:
    registry_path = Path(path)
    try:
        with registry_path.open("r", encoding="utf-8") as stream:
            document = yaml.safe_load(stream) or {}
    except (OSError, yaml.YAMLError) as exc:
        raise ServiceRegistryConfigurationError(f"Invalid metric query registry {registry_path}: {exc}") from exc

    root = _mapping(document, "root")
    raw_queries = root.get("metric_queries", root.get("metrics", {}))
    if not isinstance(raw_queries, Mapping):
        raise ServiceRegistryConfigurationError("metric_queries must be a mapping")
    queries: dict[str, str] = {}
    for template_id, raw_query in raw_queries.items():
        if isinstance(raw_query, str):
            expression = raw_query
        else:
            data = _mapping(raw_query, f"metric query {template_id}")
            expression = data.get("query", data.get("expression"))
        queries[str(template_id)] = _text(expression, f"metric query {template_id}")
    return MetricQueryRegistry(
        queries=queries,
        default_metric_query=str(root.get("default_metric_query", "generic_request_rate")),
    )


def default_service_registry_path() -> Path:
    configured = getattr(settings, "SERVICE_CATALOG_PATH", None)
    if isinstance(configured, str) and configured.strip():
        return Path(configured)
    module_path = Path(__file__).resolve()
    return module_path.parents[4] / "config" / "service_catalog.yaml"


def default_metric_queries_path() -> Path:
    configured = getattr(settings, "METRIC_QUERIES_PATH", None)
    if isinstance(configured, str) and configured.strip():
        return Path(configured)
    module_path = Path(__file__).resolve()
    return module_path.parents[4] / "config" / "metric_queries.yaml"


def default_signal_families_path() -> Path:
    configured = getattr(settings, "SIGNAL_FAMILIES_PATH", None)
    if isinstance(configured, str) and configured.strip():
        return Path(configured)
    module_path = Path(__file__).resolve()
    return module_path.parents[4] / "config" / "signal_families.yaml"


def load_configured_service_registry() -> ServiceRegistry:
    return load_service_registry(default_service_registry_path())


def load_configured_metric_queries() -> MetricQueryRegistry:
    return load_metric_queries(default_metric_queries_path())


def load_configured_signal_families() -> SignalFamilyRegistry:
    return load_signal_families(default_signal_families_path())

"""Operational Target Resolver for mapping catalog and live observation."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any
from pydantic import AnyHttpUrl

from aiops_its.lab.application_catalog import (
    ApplicationCatalog,
    ApplicationNotFoundError,
    load_configured_application_catalog,
)
from aiops_its.targets.client import TargetRuntimeClient
from aiops_its.targets.models import (
    OperationalTargetContext,
    OperationalTargetNotFound,
    OperationalTargetSummary,
    TargetEndpoint,
    TargetNotFoundError,
    TargetWorkloadSummary,
    TraceEndpointRef,
    TelemetrySourceRef,
)


class OperationalTargetResolver:
    """Resolves catalog metadata and live runtime status into immutable target context."""

    def __init__(
        self,
        catalog: ApplicationCatalog | None = None,
        runtime_client: TargetRuntimeClient | None = None,
    ) -> None:
        self._catalog = catalog
        self._runtime_client = runtime_client or TargetRuntimeClient()

    @property
    def catalog(self) -> ApplicationCatalog:
        if self._catalog is None:
            self._catalog = load_configured_application_catalog()
        return self._catalog

    async def list_targets(self) -> tuple[OperationalTargetSummary, ...]:
        """List operational summaries for all registered targets."""
        applications = self.catalog.list_applications()
        live_data_map: dict[str, dict[str, Any]] = {}
        try:
            live_items = await self._runtime_client.list_applications()
            for item in live_items:
                app_id = item.get("application_id")
                if app_id:
                    live_data_map[app_id] = item
        except Exception:
            live_data_map = {}

        now = datetime.now(timezone.utc)
        summaries: list[OperationalTargetSummary] = []
        for app in applications:
            live = live_data_map.get(app.application_id, {})
            state = str(live.get("state") or "UNKNOWN")
            observed_at = now
            if live.get("checked_at"):
                try:
                    checked_at = datetime.fromisoformat(live["checked_at"])
                    if checked_at.tzinfo is None:
                        checked_at = checked_at.replace(tzinfo=timezone.utc)
                    observed_at = checked_at
                except Exception:
                    pass

            summaries.append(
                OperationalTargetSummary(
                    target_id=app.application_id,
                    application_id=app.application_id,
                    namespace=app.namespace,
                    observed_state=state,
                    observed_at=observed_at,
                )
            )
        return tuple(summaries)

    async def resolve(self, target_id: str) -> OperationalTargetContext:
        """Resolve an immutable target context by exact-match ID."""
        if not target_id or not isinstance(target_id, str):
            raise OperationalTargetNotFound(f"Target '{target_id}' not found")

        try:
            app = self.catalog.get(target_id)
        except ApplicationNotFoundError as exc:
            raise OperationalTargetNotFound(f"Target '{target_id}' not found") from exc

        now = datetime.now(timezone.utc)
        live: dict[str, Any] = {}
        try:
            live = await self._runtime_client.get_application(target_id)
        except Exception:
            live = {}

        # Mismatched namespace check if reported by runtime
        live_ns = live.get("namespace")
        if live_ns and live_ns != app.namespace:
            raise OperationalTargetNotFound(
                f"Namespace mismatch for target '{target_id}': expected {app.namespace}, got {live_ns}"
            )

        # Parse observation timestamp
        observed_at = now
        if live.get("checked_at"):
            try:
                checked_at = datetime.fromisoformat(live["checked_at"])
                if checked_at.tzinfo is None:
                    checked_at = checked_at.replace(tzinfo=timezone.utc)
                if checked_at > now + timedelta(minutes=5):
                    raise ValueError(f"Observation timestamp is in the future: {checked_at}")
                observed_at = checked_at
            except ValueError:
                raise
            except Exception:
                pass

        observed_state = str(live.get("state") or "UNKNOWN")
        allowed_operations: frozenset[str]
        if observed_state == "READY":
            allowed_operations = frozenset({"inspect", "start_scenario", "recover"})
        elif observed_state in {"DEGRADED", "FAILED"}:
            allowed_operations = frozenset({"inspect", "recover"})
        else:
            allowed_operations = frozenset({"inspect"})

        # Extract target generation
        target_generation = str(
            live.get("target_generation")
            or live.get("generation")
            or f"gen-{app.application_id}-{int(observed_at.timestamp())}"
        )

        frontend_url: AnyHttpUrl = AnyHttpUrl(
            f"http://127.0.0.1:{app.frontend.gateway_port}"
        )

        service_ids = tuple(s.service_id for s in app.services)

        # Workloads & Endpoints
        workloads: list[TargetWorkloadSummary] = []
        for w in live.get("workloads") or []:
            if isinstance(w, dict) and "name" in w:
                workloads.append(TargetWorkloadSummary(name=w["name"], ready=bool(w.get("ready"))))
        if not workloads:
            for w_name in app.health.required_workloads:
                workloads.append(TargetWorkloadSummary(name=w_name, ready=observed_state == "READY"))

        endpoints: list[TargetEndpoint] = []
        for e in live.get("endpoints") or []:
            if isinstance(e, dict) and "name" in e:
                endpoints.append(
                    TargetEndpoint(
                        name=e["name"],
                        port=e.get("port", app.frontend.port),
                        gateway_port=e.get("gateway_port", app.frontend.gateway_port),
                        ready=bool(e.get("ready")),
                        url=e.get("url"),
                    )
                )
        if not endpoints:
            endpoints.append(
                TargetEndpoint(
                    name=app.frontend.service,
                    port=app.frontend.port,
                    gateway_port=app.frontend.gateway_port,
                    ready=observed_state == "READY",
                    url=str(frontend_url),
                )
            )

        telemetry_source_ref: TelemetrySourceRef | None = None
        trace_endpoint_ref: TraceEndpointRef | None = None
        try:
            ts = self.catalog.telemetry_sources.get(app.telemetry_source)
            configured_trace_endpoint = ts.trace_endpoints.get(app.namespace)
            if configured_trace_endpoint is not None:
                trace_endpoint_ref = TraceEndpointRef(
                    backend=configured_trace_endpoint.backend,
                    url=configured_trace_endpoint.url,
                )
            telemetry_source_ref = TelemetrySourceRef(
                source_id=ts.source_id,
                prometheus_url=ts.prometheus_url,
                loki_url=ts.loki_url,
                alertmanager_url=ts.alertmanager_url,
                cluster=ts.cluster,
                trace_endpoint=trace_endpoint_ref,
            )
        except Exception:
            pass

        return OperationalTargetContext(
            target_id=app.application_id,
            application_id=app.application_id,
            cluster=app.cluster,
            namespace=app.namespace,
            frontend_url=frontend_url,
            telemetry_source_id=app.telemetry_source,
            service_ids=service_ids,
            observed_state=observed_state,
            observed_at=observed_at,
            target_generation=target_generation,
            allowed_operations=allowed_operations,
            workloads=tuple(workloads),
            endpoints=tuple(endpoints),
            telemetry_source=telemetry_source_ref,
            trace_endpoint=trace_endpoint_ref,
        )

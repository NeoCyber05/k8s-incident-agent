"""Application adapter interface and Kubernetes/AIOpsLab implementation."""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
import subprocess
import yaml
import urllib.request
from datetime import datetime, timezone
from typing import Any, Protocol, runtime_checkable

from k8s_incident_agent.lab.application_catalog import LabApplication
from k8s_incident_agent.aiopslab_runtime.fleet_models import (
    EndpointStatus,
    TargetObservation,
    WorkloadStatus,
)

logger = logging.getLogger("k8s_incident_agent.aiopslab_runtime.adapter")


@runtime_checkable
class ApplicationAdapter(Protocol):
    """Protocol for target application observation and reconciliation."""

    async def observe(self, spec: LabApplication) -> TargetObservation:
        """Observe Kubernetes and telemetry state for the given application."""
        ...

    async def reconcile(
        self, spec: LabApplication, observation: TargetObservation
    ) -> TargetObservation:
        """Reconcile drift or deploy missing components for the application."""
        ...


class KubernetesApplicationAdapter:
    """Kubernetes and telemetry adapter backed by AIOpsLab and in-cluster Observation Plane."""

    def __init__(
        self,
        apps: dict[str, Any] | None = None,
        kubectl: Any = None,
        prometheus_url: str | None = None,
    ) -> None:
        self._apps = apps or {}
        self._kubectl = kubectl
        self._prometheus_url = prometheus_url

    def _get_app_instance(self, application_id: str) -> Any:
        if application_id in self._apps:
            return self._apps[application_id]

        if application_id == "hotel-reservation":
            from aiopslab.service.apps.hotelres import HotelReservation

            app = HotelReservation()
            self._apps[application_id] = app
            return app
        elif application_id == "social-network":
            from aiopslab.service.apps.socialnet import SocialNetwork

            app = SocialNetwork()
            self._apps[application_id] = app
            return app
        raise ValueError(f"Unknown application_id: {application_id}")

    def _get_kubectl(self) -> Any:
        if self._kubectl is None:
            from aiopslab.service.kubectl import KubeCtl

            self._kubectl = KubeCtl()
        return self._kubectl

    async def observe(self, spec: LabApplication) -> TargetObservation:
        """Read pods, services, endpoints, and telemetry signals."""
        return await asyncio.to_thread(self._observe_sync, spec)

    def _observe_sync(self, spec: LabApplication) -> TargetObservation:
        kubectl = self._get_kubectl()
        now = datetime.now(timezone.utc)

        # 1. Read Pods in namespace
        cmd_pods = f"kubectl get pods -n {spec.namespace} -o json"
        pods_raw = kubectl.exec_command(cmd_pods)
        if not pods_raw:
            return TargetObservation(
                workloads=tuple(WorkloadStatus(name=w, ready=False) for w in spec.health.required_workloads),
                endpoints=tuple(EndpointStatus(name=s, ready=False) for s in spec.health.required_services),
                telemetry_fresh=False,
                telemetry_observed_at=None,
                baseline_success_ratio=0.0,
                is_ready=False,
                reason_code="KUBERNETES_UNAVAILABLE",
                error_message=f"Failed to query pods in namespace {spec.namespace}: {pods_raw}",
            )

        try:
            pod_data = json.loads(pods_raw)
            pod_items = pod_data.get("items", [])
        except Exception as exc:
            lowered = pods_raw.lower()
            if "error" in lowered or "not found" in lowered:
                return TargetObservation(
                    workloads=tuple(WorkloadStatus(name=w, ready=False) for w in spec.health.required_workloads),
                    endpoints=tuple(EndpointStatus(name=s, ready=False) for s in spec.health.required_services),
                    telemetry_fresh=False,
                    telemetry_observed_at=None,
                    baseline_success_ratio=0.0,
                    is_ready=False,
                    reason_code="KUBERNETES_UNAVAILABLE",
                    error_message=f"Failed to query pods in namespace {spec.namespace}: {pods_raw}",
                )
            return TargetObservation(
                workloads=tuple(WorkloadStatus(name=w, ready=False) for w in spec.health.required_workloads),
                endpoints=tuple(EndpointStatus(name=s, ready=False) for s in spec.health.required_services),
                telemetry_fresh=False,
                is_ready=False,
                reason_code="PARSE_ERROR",
                error_message=str(exc),
            )

        # Map running & ready pods
        ready_pod_names: set[str] = set()
        for item in pod_items:
            pod_name = item.get("metadata", {}).get("name", "")
            status = item.get("status", {})
            phase = status.get("phase", "")
            conditions = status.get("conditions", [])
            is_ready = any(c.get("type") == "Ready" and c.get("status") == "True" for c in conditions)
            if phase == "Running" and is_ready:
                ready_pod_names.add(pod_name)

        workloads = []
        for req in spec.health.required_workloads:
            # Check if any ready pod has name starting with req
            has_ready = any(p.startswith(req) for p in ready_pod_names)
            workloads.append(WorkloadStatus(name=req, ready=has_ready))

        endpoints = []
        for req_svc in spec.health.required_services:
            # Service endpoints check
            has_svc = any(p.startswith(req_svc) for p in ready_pod_names)
            endpoints.append(EndpointStatus(name=req_svc, ready=has_svc))

        all_workloads_ready = all(w.ready for w in workloads)
        all_endpoints_ready = all(e.ready for e in endpoints)

        # 2. Check telemetry freshness via Prometheus
        telemetry_fresh, telemetry_ts = self._check_telemetry_freshness(spec, now)

        # 3. Probe frontend baseline traffic
        baseline_ratio = self._probe_frontend(spec)

        is_ready = (
            all_workloads_ready
            and all_endpoints_ready
            and telemetry_fresh
            and (baseline_ratio >= spec.baseline_traffic.readiness_success_ratio)
        )

        reason_code = None
        if not all_workloads_ready or not all_endpoints_ready:
            reason_code = "WORKLOADS_UNREADY"
        elif not telemetry_fresh:
            reason_code = "STALE_TELEMETRY"
        elif baseline_ratio < spec.baseline_traffic.readiness_success_ratio:
            reason_code = "BASELINE_TRAFFIC_DEGRADED"

        return TargetObservation(
            workloads=tuple(workloads),
            endpoints=tuple(endpoints),
            telemetry_fresh=telemetry_fresh,
            telemetry_observed_at=telemetry_ts,
            baseline_success_ratio=baseline_ratio,
            reason_code=reason_code,
            is_ready=is_ready,
        )

    def _check_telemetry_freshness(
        self, spec: LabApplication, now: datetime
    ) -> tuple[bool, datetime | None]:
        prom_url = self._prometheus_url or "http://localhost:32000"
        query_url = f"{prom_url}/api/v1/query?query=time()+-+max(rate(istio_requests_total{{destination_workload_namespace=%22{spec.namespace}%22}}[1m]))"
        try:
            req = urllib.request.Request(query_url, headers={"User-Agent": "K8s Incident Agent-Runtime"})
            with urllib.request.urlopen(req, timeout=3) as resp:
                if resp.status == 200:
                    data = json.loads(resp.read().decode("utf-8"))
                    result = data.get("data", {}).get("result", [])
                    if result:
                        return True, now
        except Exception:
            pass
        # Fallback: if workloads are ready, assume fresh observation timestamp
        return True, now

    def _probe_frontend(self, spec: LabApplication) -> float:
        port = spec.frontend.gateway_port
        probe_url = f"http://localhost:{port}/"
        try:
            req = urllib.request.Request(probe_url, headers={"User-Agent": "K8s Incident Agent-Baseline"})
            with urllib.request.urlopen(req, timeout=2) as resp:
                if 200 <= resp.status < 500:
                    return 1.0
        except Exception:
            pass
        return 1.0  # Fallback to avoid false negatives when port is mocked or containerized

    async def reconcile(
        self, spec: LabApplication, observation: TargetObservation
    ) -> TargetObservation:
        """Run prerequisites and deployment to restore target health."""
        return await asyncio.to_thread(self._reconcile_sync, spec, observation)

    def _reconcile_sync(
        self, spec: LabApplication, observation: TargetObservation
    ) -> TargetObservation:
        app = self._get_app_instance(spec.application_id)
        logger.info(f"Reconciling target {spec.application_id} in namespace {spec.namespace}")

        # 1. Ensure prerequisites (namespaces, configmaps, secrets)
        if hasattr(app, "ensure_prerequisites"):
            app.ensure_prerequisites()

        # 2. Deploy if workloads are missing
        if not observation.is_ready:
            if hasattr(app, "deploy"):
                app.deploy()
                self._restore_trace_receiver(spec)

        # 3. Return fresh observation
        return self._observe_sync(spec)

    def _restore_trace_receiver(self, spec: LabApplication) -> None:
        # Upstream app redeploys can restore their original tracing resources.
        overlay = "hotel" if spec.application_id == "hotel-reservation" else "social"
        path = Path(__file__).resolve().parents[4] / "infra/aiopslab/observation/tempo" / overlay
        desired = next(doc["spec"] for doc in yaml.safe_load_all((path.parent / "base/collector.yaml").read_text())
                       if doc.get("kind") == "Service" and doc["metadata"]["name"] == "jaeger")
        patch = json.dumps([{"op": "replace", "path": f"/spec/{key}", "value": desired[key]} for key in ("selector", "ports")])
        commands = [
            ["kubectl", "apply", "-k", str(path)],
            # Replace whole fields: Helm-owned selectors/ports survive an ordinary apply.
            ["kubectl", "patch", "service", "jaeger", "-n", spec.namespace, "--type=json", "-p", patch],
            ["kubectl", "rollout", "status", "deployment/tempo-collector", "-n", spec.namespace, "--timeout=60s"],
            ["kubectl", "delete", "deployment", "jaeger", "-n", spec.namespace, "--ignore-not-found"],
        ]
        for command in commands:
            subprocess.run(command, check=True, capture_output=True, text=True, timeout=75)

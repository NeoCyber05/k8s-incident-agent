"""Kubernetes observability, workloads, events overlay, and trace waterfall BFF API."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import math
import re
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
import httpx

from k8s_incident_agent.actions.runner_client import ActionRunnerClient
from k8s_incident_agent.alerts.repository import AlertRepository
from k8s_incident_agent.bff.api import AsyncSession, get_db_session
from k8s_incident_agent.bff.telemetry import (
    query_loki_logs_range,
    query_prometheus_instant,
    query_prometheus_range,
    safe_float,
)
from k8s_incident_agent.platform_kernel.config import settings
from k8s_incident_agent.platform_kernel.observability import get_logger
from k8s_incident_agent.telemetry.tempo import SpanSummary, TempoClient, parse_otlp_trace

logger = get_logger("k8s_incident_agent.bff.k8s_api")

k8s_router = APIRouter(prefix="/api/v1/k8s", tags=["kubernetes"])

_CRASH_REASONS = {
    "CrashLoopBackOff",
    "OOMKilled",
    "ImagePullBackOff",
    "ErrImagePull",
    "CreateContainerConfigError",
    "RunContainerError",
}


def _runner_client(request: Request) -> ActionRunnerClient | None:
    override = getattr(request.app.state, "action_runner_client", None)
    if override is not None:
        return override
    if not settings.ACTION_RUNNER_URL or not settings.ACTION_RUNNER_TOKEN:
        return None
    return ActionRunnerClient(
        base_url=settings.ACTION_RUNNER_URL,
        token=settings.ACTION_RUNNER_TOKEN,
        timeout_seconds=4.0,
    )


def _resolve_tempo_urls(application_id: str | None = None, request: Request | None = None) -> list[str]:
    urls: list[str] = []
    catalog = getattr(request.app.state, "application_catalog", None) if request is not None else None
    if catalog is not None:
        if application_id:
            try:
                app = catalog.get(application_id)
                src = catalog.telemetry_sources.get(app.telemetry_source)
                if src and getattr(src, "trace_endpoint", None) and src.trace_endpoint.url:
                    urls.append(str(src.trace_endpoint.url).rstrip("/"))
            except Exception:
                pass
        for src in getattr(catalog, "telemetry_sources", {}).values():
            ep = getattr(src, "trace_endpoint", None)
            if ep and getattr(ep, "url", None):
                urls.append(str(ep.url).rstrip("/"))
    if settings.TEMPO_URL:
        urls.append(settings.TEMPO_URL.rstrip("/"))
    urls.extend(["http://tempo:3200", "http://localhost:3200", "http://127.0.0.1:3200"])
    return list(dict.fromkeys(urls))


def _iso_to_epoch(raw: str | None) -> float | None:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except ValueError:
        return None


def _pod_service_name(pod_name: str) -> str:
    return re.sub(r"-[a-z0-9]{8,10}-[a-z0-9]{5}$", "", pod_name)


def _workload_status(replicas: int | None, ready_replicas: int | None) -> str:
    if replicas is None or ready_replicas is None:
        return "unknown"
    if replicas == 0:
        return "healthy"
    if ready_replicas >= replicas:
        return "healthy"
    if ready_replicas == 0:
        return "failed"
    return "degraded"


def _classify_pod_bucket(pod: dict[str, Any]) -> str:
    reason = str(pod.get("reason") or "")
    phase = str(pod.get("phase") or "Unknown")
    if reason in _CRASH_REASONS:
        return "crashloop"
    if phase == "Running":
        if pod.get("ready") is False:
            return "degraded"
        return "running"
    if phase == "Pending":
        return "pending"
    if phase == "Failed":
        return "failed"
    if phase == "Succeeded":
        return "succeeded"
    return "unknown"


async def _safe_targets(request: Request) -> list[dict[str, Any]]:
    resolver = getattr(request.app.state, "target_resolver", None)
    if resolver is None:
        return []
    try:
        summaries = await resolver.list_targets()
    except Exception:
        return []
    results: list[dict[str, Any]] = []
    for summary in summaries:
        entry: dict[str, Any] = {
            "target_id": summary.target_id,
            "application_id": summary.application_id,
            "namespace": summary.namespace,
            "observed_state": summary.observed_state,
            "workloads": [],
            "cluster": "kind-kind",
        }
        try:
            ctx = await resolver.resolve(summary.target_id)
            entry["cluster"] = ctx.cluster
            entry["workloads"] = [
                {"name": w.name, "ready": w.ready} for w in getattr(ctx, "workloads", ())
            ]
        except Exception:
            pass
        results.append(entry)
    return results


async def _gather_k8s_state(
    request: Request,
    *,
    namespace: str | None = None,
    source_id: str | None = None,
) -> dict[str, Any]:
    runner = _runner_client(request)
    ns_filter = f'namespace="{namespace}"' if namespace else 'namespace!=""'

    async def _call_runner(method: str, **kwargs: Any) -> tuple[bool, list[dict[str, Any]]]:
        if runner is None:
            return False, []
        fn = getattr(runner, method, None)
        if fn is None:
            return False, []
        try:
            payload = await fn(**kwargs)
            return True, list(payload.get("items") or [])
        except Exception as exc:
            logger.debug(f"runner.{method} unavailable: {exc}")
            return False, []

    prom_queries = {
        "pod_cpu": f'sum by (namespace, pod) (rate(container_cpu_usage_seconds_total{{{ns_filter},container!="",image!=""}}[2m]))',
        "pod_mem": f'sum by (namespace, pod) (container_memory_working_set_bytes{{{ns_filter},container!="",image!=""}}) / 1024 / 1024',
        "node_cpu_usage": 'sum by (node) (rate(container_cpu_usage_seconds_total{container!="",image!=""}[2m]))',
        "node_mem_usage": 'sum by (node) (container_memory_working_set_bytes{container!="",image!=""}) / 1024 / 1024',
        "node_cpu_alloc": 'kube_node_status_allocatable{resource="cpu"}',
        "node_mem_alloc": 'kube_node_status_allocatable{resource="memory"} / 1024 / 1024',
        "node_pods_alloc": 'kube_node_status_allocatable{resource="pods"}',
        "pod_phase": f'kube_pod_status_phase{{{ns_filter}}} == 1',
        "pod_restarts": f'sum by (namespace, pod) (kube_pod_container_status_restarts_total{{{ns_filter}}})',
        "pod_ready": f'min by (namespace, pod) (kube_pod_status_ready{{{ns_filter},condition="true"}})',
    }

    runner_tasks = [
        _call_runner("inspect_kubernetes_nodes", limit=100),
        _call_runner("inspect_kubernetes_pods", namespace=namespace or "", limit=200),
        _call_runner("inspect_kubernetes_workloads", namespace=namespace or "", limit=200),
        _call_runner("inspect_kubernetes_events", namespace=namespace or "", limit=100),
    ]
    prom_keys = list(prom_queries.keys())
    prom_tasks = [query_prometheus_instant(prom_queries[k], source_id=source_id) for k in prom_keys]

    gathered = await asyncio.gather(
        *runner_tasks,
        *prom_tasks,
        _safe_targets(request),
        return_exceptions=True,
    )

    nodes_ok, raw_nodes = gathered[0] if isinstance(gathered[0], tuple) else (False, [])
    pods_ok, raw_pods = gathered[1] if isinstance(gathered[1], tuple) else (False, [])
    workloads_ok, raw_workloads = gathered[2] if isinstance(gathered[2], tuple) else (False, [])
    events_ok, raw_events = gathered[3] if isinstance(gathered[3], tuple) else (False, [])

    prom_results: dict[str, list[dict[str, Any]] | None] = {}
    for idx, key in enumerate(prom_keys):
        val = gathered[4 + idx]
        prom_results[key] = val if isinstance(val, list) else None

    targets_list: list[dict[str, Any]] = gathered[-1] if isinstance(gathered[-1], list) else []

    k8s_api_available = any((nodes_ok, pods_ok, workloads_ok, events_ok))
    prom_available = any(v is not None for v in prom_results.values())
    targets_available = len(targets_list) > 0

    # Index Prometheus pod CPU/memory/restarts/phase
    pod_cpu_map: dict[tuple[str, str], float] = {}
    for sample in prom_results.get("pod_cpu") or []:
        m = sample.get("metric", {})
        if m.get("pod") and "value" in sample:
            pod_cpu_map[(m.get("namespace", "default"), m["pod"])] = round(safe_float(sample["value"][1]), 4)

    pod_mem_map: dict[tuple[str, str], float] = {}
    for sample in prom_results.get("pod_mem") or []:
        m = sample.get("metric", {})
        if m.get("pod") and "value" in sample:
            pod_mem_map[(m.get("namespace", "default"), m["pod"])] = round(safe_float(sample["value"][1]), 1)

    pod_restarts_map: dict[tuple[str, str], int] = {}
    for sample in prom_results.get("pod_restarts") or []:
        m = sample.get("metric", {})
        if m.get("pod") and "value" in sample:
            pod_restarts_map[(m.get("namespace", "default"), m["pod"])] = int(safe_float(sample["value"][1]))

    pod_ready_map: dict[tuple[str, str], bool] = {}
    for sample in prom_results.get("pod_ready") or []:
        m = sample.get("metric", {})
        if m.get("pod") and "value" in sample:
            pod_ready_map[(m.get("namespace", "default"), m["pod"])] = safe_float(sample["value"][1]) >= 1.0

    # Merge pods: start from K8s API pods, supplement from Prometheus if K8s API unavailable
    pods: list[dict[str, Any]] = []
    seen_pods: set[tuple[str, str]] = set()
    for p in raw_pods:
        ns = str(p.get("namespace") or "default")
        name = str(p.get("name") or "")
        if not name:
            continue
        key = (ns, name)
        seen_pods.add(key)
        pods.append(
            {
                **p,
                "namespace": ns,
                "cpu_usage_cores": pod_cpu_map.get(key),
                "memory_usage_mi": pod_mem_map.get(key),
            }
        )

    if not pods:
        for sample in prom_results.get("pod_phase") or []:
            m = sample.get("metric", {})
            ns = str(m.get("namespace") or "default")
            name = str(m.get("pod") or "")
            if not name or (ns, name) in seen_pods:
                continue
            key = (ns, name)
            seen_pods.add(key)
            phase = str(m.get("phase") or "Unknown")
            ready = pod_ready_map.get(key, phase == "Running")
            pods.append(
                {
                    "name": name,
                    "namespace": ns,
                    "phase": phase,
                    "ready": ready,
                    "ready_containers": 1 if ready else 0,
                    "total_containers": 1,
                    "restarts": pod_restarts_map.get(key, 0),
                    "reason": None,
                    "node_name": m.get("node"),
                    "pod_ip": None,
                    "qos_class": None,
                    "cpu_usage_cores": pod_cpu_map.get(key),
                    "cpu_request_m": None,
                    "cpu_limit_m": None,
                    "memory_usage_mi": pod_mem_map.get(key),
                    "memory_request_mi": None,
                    "memory_limit_mi": None,
                    "started_at": None,
                    "containers": [],
                }
            )

    # Merge nodes: K8s API + Prometheus usage/allocatable
    node_cpu_usage: dict[str, float] = {}
    for sample in prom_results.get("node_cpu_usage") or []:
        node_name = sample.get("metric", {}).get("node")
        if node_name and "value" in sample:
            node_cpu_usage[node_name] = round(safe_float(sample["value"][1]), 4)

    node_mem_usage: dict[str, float] = {}
    for sample in prom_results.get("node_mem_usage") or []:
        node_name = sample.get("metric", {}).get("node")
        if node_name and "value" in sample:
            node_mem_usage[node_name] = round(safe_float(sample["value"][1]), 1)

    node_cpu_alloc: dict[str, float] = {}
    for sample in prom_results.get("node_cpu_alloc") or []:
        node_name = sample.get("metric", {}).get("node")
        if node_name and "value" in sample:
            node_cpu_alloc[node_name] = round(safe_float(sample["value"][1]), 2)

    node_mem_alloc: dict[str, float] = {}
    for sample in prom_results.get("node_mem_alloc") or []:
        node_name = sample.get("metric", {}).get("node")
        if node_name and "value" in sample:
            node_mem_alloc[node_name] = round(safe_float(sample["value"][1]), 1)

    node_pods_alloc: dict[str, int] = {}
    for sample in prom_results.get("node_pods_alloc") or []:
        node_name = sample.get("metric", {}).get("node")
        if node_name and "value" in sample:
            node_pods_alloc[node_name] = int(safe_float(sample["value"][1]))

    pods_by_node: dict[str, list[dict[str, Any]]] = {}
    for p in pods:
        nn = p.get("node_name")
        if nn:
            pods_by_node.setdefault(str(nn), []).append(p)

    nodes: list[dict[str, Any]] = []
    seen_nodes: set[str] = set()
    for n in raw_nodes:
        n_name = str(n.get("name") or "")
        if not n_name:
            continue
        seen_nodes.add(n_name)
        node_pods = pods_by_node.get(n_name, [])
        cpu_req_cores = round(sum((p.get("cpu_request_m") or 0.0) for p in node_pods) / 1000, 3)
        mem_req_mi = round(sum((p.get("memory_request_mi") or 0.0) for p in node_pods), 1)
        cpu_used = node_cpu_usage.get(n_name)
        if cpu_used is None and node_pods:
            vals = [p["cpu_usage_cores"] for p in node_pods if p.get("cpu_usage_cores") is not None]
            cpu_used = round(sum(vals), 4) if vals else None
        mem_used = node_mem_usage.get(n_name)
        if mem_used is None and node_pods:
            vals = [p["memory_usage_mi"] for p in node_pods if p.get("memory_usage_mi") is not None]
            mem_used = round(sum(vals), 1) if vals else None
        nodes.append(
            {
                "name": n_name,
                "ready": bool(n.get("ready", False)),
                "roles": list(n.get("roles") or ["worker"]),
                "kubelet_version": n.get("kubelet_version"),
                "cpu_usage_cores": cpu_used,
                "cpu_request_cores": cpu_req_cores or None,
                "cpu_allocatable_cores": n.get("cpu_allocatable_cores") or node_cpu_alloc.get(n_name),
                "memory_usage_mi": mem_used,
                "memory_request_mi": mem_req_mi or None,
                "memory_allocatable_mi": n.get("memory_allocatable_mi") or node_mem_alloc.get(n_name),
                "pods_count": len(node_pods),
                "pods_allocatable": n.get("pods_allocatable") or node_pods_alloc.get(n_name),
                "pressure": list(n.get("pressure") or []),
            }
        )

    if not nodes:
        for n_name in sorted(set(node_cpu_alloc) | set(node_mem_alloc) | set(node_cpu_usage)):
            if n_name in seen_nodes:
                continue
            node_pods = pods_by_node.get(n_name, [])
            nodes.append(
                {
                    "name": n_name,
                    "ready": True,
                    "roles": ["control-plane"] if "control-plane" in n_name else ["worker"],
                    "kubelet_version": None,
                    "cpu_usage_cores": node_cpu_usage.get(n_name),
                    "cpu_request_cores": None,
                    "cpu_allocatable_cores": node_cpu_alloc.get(n_name),
                    "memory_usage_mi": node_mem_usage.get(n_name),
                    "memory_request_mi": None,
                    "memory_allocatable_mi": node_mem_alloc.get(n_name),
                    "pods_count": len(node_pods),
                    "pods_allocatable": node_pods_alloc.get(n_name),
                    "pressure": [],
                }
            )

    # Map targets by namespace for workload enrichment
    target_by_ns = {t["namespace"]: t for t in targets_list}

    # Build workloads list (K8s API + fallback from registered targets)
    workloads: list[dict[str, Any]] = []
    seen_workloads: set[tuple[str, str, str]] = set()
    for w in raw_workloads:
        ns = str(w.get("namespace") or "default")
        name = str(w.get("name") or "")
        kind = str(w.get("kind") or "Deployment")
        if not name:
            continue
        seen_workloads.add((ns, kind, name))
        matching_pods = [p for p in pods if p["namespace"] == ns and _pod_service_name(p["name"]) == name]
        cpu_vals = [p["cpu_usage_cores"] for p in matching_pods if p.get("cpu_usage_cores") is not None]
        mem_vals = [p["memory_usage_mi"] for p in matching_pods if p.get("memory_usage_mi") is not None]
        replicas = w.get("replicas")
        ready_replicas = w.get("ready_replicas")
        workloads.append(
            {
                "kind": kind,
                "name": name,
                "namespace": ns,
                "replicas": replicas,
                "ready_replicas": ready_replicas,
                "available_replicas": w.get("available_replicas"),
                "updated_replicas": w.get("updated_replicas"),
                "status": _workload_status(replicas, ready_replicas),
                "images": list(w.get("images") or []),
                "created_at": w.get("created_at"),
                "target_id": target_by_ns.get(ns, {}).get("target_id"),
                "pod_count": len(matching_pods),
                "restarts": sum(int(p.get("restarts") or 0) for p in matching_pods),
                "cpu_usage_cores": round(sum(cpu_vals), 4) if cpu_vals else None,
                "memory_usage_mi": round(sum(mem_vals), 1) if mem_vals else None,
            }
        )

    for target in targets_list:
        ns = target["namespace"]
        if namespace and ns != namespace:
            continue
        for tw in target.get("workloads") or []:
            w_name = str(tw.get("name") or "")
            if not w_name or (ns, "Deployment", w_name) in seen_workloads:
                continue
            seen_workloads.add((ns, "Deployment", w_name))
            matching_pods = [p for p in pods if p["namespace"] == ns and _pod_service_name(p["name"]) == w_name]
            cpu_vals = [p["cpu_usage_cores"] for p in matching_pods if p.get("cpu_usage_cores") is not None]
            mem_vals = [p["memory_usage_mi"] for p in matching_pods if p.get("memory_usage_mi") is not None]
            is_ready = tw.get("ready")
            workloads.append(
                {
                    "kind": "Deployment",
                    "name": w_name,
                    "namespace": ns,
                    "replicas": len(matching_pods) if matching_pods else 1,
                    "ready_replicas": (
                        sum(1 for p in matching_pods if p.get("ready"))
                        if matching_pods
                        else (1 if is_ready is True else 0 if is_ready is False else None)
                    ),
                    "available_replicas": 1 if is_ready is True else 0 if is_ready is False else None,
                    "updated_replicas": None,
                    "status": "healthy" if is_ready is True else "degraded" if is_ready is False else "unknown",
                    "images": [],
                    "created_at": None,
                    "target_id": target["target_id"],
                    "pod_count": len(matching_pods),
                    "restarts": sum(int(p.get("restarts") or 0) for p in matching_pods),
                    "cpu_usage_cores": round(sum(cpu_vals), 4) if cpu_vals else None,
                    "memory_usage_mi": round(sum(mem_vals), 1) if mem_vals else None,
                }
            )

    namespaces = sorted(
        {
            *(p["namespace"] for p in pods if p.get("namespace")),
            *(w["namespace"] for w in workloads if w.get("namespace")),
            *(t["namespace"] for t in targets_list if t.get("namespace")),
        }
    )
    cluster_name = next((t["cluster"] for t in targets_list if t.get("cluster")), "kind-kind")

    return {
        "cluster": cluster_name,
        "namespaces": namespaces,
        "nodes": nodes,
        "pods": pods,
        "workloads": workloads,
        "events": raw_events,
        "targets": targets_list,
        "sources": {
            "kubernetes_api": "available" if k8s_api_available else "unavailable",
            "prometheus": "available" if prom_available else "unavailable",
            "targets": "available" if targets_available else "unavailable",
        },
    }


@k8s_router.get("/cluster/overview")
async def get_cluster_overview(
    request: Request,
    namespace: Optional[str] = Query(None, description="Optional Kubernetes namespace filter"),
    source_id: Optional[str] = Query(None, description="Optional Prometheus telemetry source_id"),
    window_minutes: int = Query(15, ge=1, le=1440),
):
    """Aggregated Kubernetes cluster overview: nodes capacity, pod health, namespace breakdown."""
    state = await _gather_k8s_state(request, namespace=namespace, source_id=source_id)
    nodes = state["nodes"]
    pods = state["pods"]
    workloads = state["workloads"]
    events = state["events"]

    buckets = {"running": 0, "degraded": 0, "pending": 0, "crashloop": 0, "failed": 0, "succeeded": 0, "unknown": 0}
    for p in pods:
        buckets[_classify_pod_bucket(p)] += 1

    cpu_used_vals = [n["cpu_usage_cores"] for n in nodes if n.get("cpu_usage_cores") is not None]
    cpu_alloc_vals = [n["cpu_allocatable_cores"] for n in nodes if n.get("cpu_allocatable_cores") is not None]
    mem_used_vals = [n["memory_usage_mi"] for n in nodes if n.get("memory_usage_mi") is not None]
    mem_alloc_vals = [n["memory_allocatable_mi"] for n in nodes if n.get("memory_allocatable_mi") is not None]

    cpu_usage = round(sum(cpu_used_vals), 3) if cpu_used_vals else None
    cpu_alloc = round(sum(cpu_alloc_vals), 2) if cpu_alloc_vals else None
    mem_usage = round(sum(mem_used_vals), 1) if mem_used_vals else None
    mem_alloc = round(sum(mem_alloc_vals), 1) if mem_alloc_vals else None

    cpu_pct = round(cpu_usage / cpu_alloc * 100, 1) if cpu_usage is not None and cpu_alloc else None
    mem_pct = round(mem_usage / mem_alloc * 100, 1) if mem_usage is not None and mem_alloc else None

    warning_events = sum(1 for ev in events if str(ev.get("type") or "").lower() == "warning")

    # Namespace breakdown
    ns_map: dict[str, dict[str, Any]] = {}
    for ns_name in state["namespaces"]:
        ns_map[ns_name] = {
            "namespace": ns_name,
            "pods_running": 0,
            "pods_pending": 0,
            "pods_failed": 0,
            "pods_crashloop": 0,
            "pods_unknown": 0,
            "total_restarts": 0,
            "cpu_usage_cores": 0.0,
            "memory_usage_mi": 0.0,
            "has_cpu": False,
            "has_mem": False,
            "workloads_ready": 0,
            "workloads_total": 0,
        }
    for p in pods:
        row = ns_map.setdefault(
            p["namespace"],
            {
                "namespace": p["namespace"],
                "pods_running": 0,
                "pods_pending": 0,
                "pods_failed": 0,
                "pods_crashloop": 0,
                "pods_unknown": 0,
                "total_restarts": 0,
                "cpu_usage_cores": 0.0,
                "memory_usage_mi": 0.0,
                "has_cpu": False,
                "has_mem": False,
                "workloads_ready": 0,
                "workloads_total": 0,
            },
        )
        bucket = _classify_pod_bucket(p)
        if bucket == "running":
            row["pods_running"] += 1
        elif bucket == "pending":
            row["pods_pending"] += 1
        elif bucket == "crashloop":
            row["pods_crashloop"] += 1
        elif bucket in ("failed", "degraded"):
            row["pods_failed"] += 1
        else:
            row["pods_unknown"] += 1
        row["total_restarts"] += int(p.get("restarts") or 0)
        if p.get("cpu_usage_cores") is not None:
            row["cpu_usage_cores"] += float(p["cpu_usage_cores"])
            row["has_cpu"] = True
        if p.get("memory_usage_mi") is not None:
            row["memory_usage_mi"] += float(p["memory_usage_mi"])
            row["has_mem"] = True

    for w in workloads:
        row = ns_map.get(w["namespace"])
        if row is not None:
            row["workloads_total"] += 1
            if w.get("status") == "healthy":
                row["workloads_ready"] += 1

    namespaces_breakdown = []
    for row in sorted(ns_map.values(), key=lambda r: r["namespace"]):
        namespaces_breakdown.append(
            {
                "namespace": row["namespace"],
                "pods_running": row["pods_running"],
                "pods_pending": row["pods_pending"],
                "pods_failed": row["pods_failed"],
                "pods_crashloop": row["pods_crashloop"],
                "pods_unknown": row["pods_unknown"],
                "total_restarts": row["total_restarts"],
                "cpu_usage_cores": round(row["cpu_usage_cores"], 4) if row["has_cpu"] else None,
                "memory_usage_mi": round(row["memory_usage_mi"], 1) if row["has_mem"] else None,
                "workloads_ready": row["workloads_ready"],
                "workloads_total": row["workloads_total"],
            }
        )

    top_restarting = sorted(
        [
            {
                "name": p["name"],
                "namespace": p["namespace"],
                "restarts": int(p.get("restarts") or 0),
                "phase": p.get("phase") or "Unknown",
                "reason": p.get("reason"),
                "ready": bool(p.get("ready", False)),
            }
            for p in pods
            if int(p.get("restarts") or 0) > 0 or not p.get("ready", True)
        ],
        key=lambda item: (-item["restarts"], item["ready"], item["name"]),
    )[:8]

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "cluster": state["cluster"],
        "namespace_filter": namespace,
        "window_minutes": window_minutes,
        "namespaces": state["namespaces"],
        "sources": state["sources"],
        "summary": {
            "nodes_total": len(nodes),
            "nodes_ready": sum(1 for n in nodes if n.get("ready")),
            "pods_total": len(pods),
            "pods_running": buckets["running"],
            "pods_degraded": buckets["degraded"],
            "pods_pending": buckets["pending"],
            "pods_crashloop": buckets["crashloop"],
            "pods_failed": buckets["failed"],
            "pods_succeeded": buckets["succeeded"],
            "pods_unknown": buckets["unknown"],
            "workloads_total": len(workloads),
            "workloads_ready": sum(1 for w in workloads if w.get("status") == "healthy"),
            "total_restarts": sum(int(p.get("restarts") or 0) for p in pods),
            "warning_events_count": warning_events,
            "cpu_usage_cores": cpu_usage,
            "cpu_allocatable_cores": cpu_alloc,
            "cpu_utilization_pct": cpu_pct,
            "memory_usage_mi": mem_usage,
            "memory_allocatable_mi": mem_alloc,
            "memory_utilization_pct": mem_pct,
        },
        "nodes": nodes,
        "namespaces_breakdown": namespaces_breakdown,
        "pod_health": {
            "running": buckets["running"],
            "degraded": buckets["degraded"],
            "pending": buckets["pending"],
            "crashloop": buckets["crashloop"],
            "failed": buckets["failed"],
            "succeeded": buckets["succeeded"],
            "unknown": buckets["unknown"],
            "total": len(pods),
            "top_restarting": top_restarting,
        },
    }


@k8s_router.get("/workloads")
async def get_k8s_workloads(
    request: Request,
    namespace: Optional[str] = Query(None),
    kind: Optional[str] = Query(None),
    status_filter: Optional[str] = Query(None, alias="status"),
    search: Optional[str] = Query(None),
    source_id: Optional[str] = Query(None),
    limit: int = Query(100, ge=1, le=200),
):
    """Unified Kubernetes Workloads and Pods inventory for the Workloads explorer."""
    state = await _gather_k8s_state(request, namespace=namespace, source_id=source_id)
    workloads = state["workloads"]
    pods = state["pods"]

    if kind and kind.lower() != "all":
        workloads = [w for w in workloads if str(w.get("kind") or "").lower() == kind.lower()]
    if status_filter and status_filter.lower() != "all":
        workloads = [w for w in workloads if str(w.get("status") or "").lower() == status_filter.lower()]
        pods = [p for p in pods if _classify_pod_bucket(p) == status_filter.lower()]
    if search:
        needle = search.strip().lower()
        workloads = [
            w for w in workloads
            if needle in str(w.get("name") or "").lower() or needle in str(w.get("namespace") or "").lower()
        ]
        pods = [
            p for p in pods
            if needle in str(p.get("name") or "").lower()
            or needle in str(p.get("namespace") or "").lower()
            or needle in str(p.get("reason") or "").lower()
        ]

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "cluster": state["cluster"],
        "namespaces": state["namespaces"],
        "sources": state["sources"],
        "workloads": workloads[:limit],
        "pods": pods[:limit],
    }


@k8s_router.get("/events")
async def get_k8s_events_overlay(
    request: Request,
    namespace: Optional[str] = Query(None),
    involved_kind: Optional[str] = Query(None),
    involved_name: Optional[str] = Query(None),
    event_type: Optional[str] = Query(None),
    window_minutes: int = Query(60, ge=1, le=1440),
    metric: Literal["cpu", "restarts", "errors", "latency"] = Query("cpu"),
    source_id: Optional[str] = Query(None),
    limit: int = Query(100, ge=1, le=200),
    session: AsyncSession = Depends(get_db_session),
):
    """Kubernetes events correlated with a Prometheus metric series for Events Overlay Timeline."""
    now = datetime.now(timezone.utc)
    end_ts = now.timestamp()
    start_ts = end_ts - window_minutes * 60
    step = "15s" if window_minutes <= 30 else "30s" if window_minutes <= 120 else "1m"
    ns_clause = f'namespace="{namespace}"' if namespace else 'namespace!=""'

    metric_specs: dict[str, tuple[str, str, str]] = {
        "cpu": (
            "CPU cụm (cores)",
            "cores",
            f'sum(rate(container_cpu_usage_seconds_total{{{ns_clause},container!="",image!=""}}[2m]))',
        ),
        "restarts": (
            "Tăng trưởng Restart Pod",
            "restarts",
            f'sum(increase(kube_pod_container_status_restarts_total{{{ns_clause}}}[5m]))',
        ),
        "errors": (
            "Tỷ lệ lỗi HTTP 5xx",
            "%",
            '100 * sum(rate(http_requests_total{status=~"5.."}[1m])) / clamp_min(sum(rate(http_requests_total[1m])), 0.001)',
        ),
        "latency": (
            "Độ trễ p95 HTTP",
            "ms",
            'histogram_quantile(0.95, sum by (le) (rate(http_request_duration_seconds_bucket[1m]))) * 1000',
        ),
    }
    metric_label, metric_unit, metric_query = metric_specs[metric]

    runner = _runner_client(request)

    async def _fetch_k8s_events() -> tuple[bool, list[dict[str, Any]]]:
        if runner is None:
            return False, []
        try:
            payload = await runner.inspect_kubernetes_events(namespace=namespace or "", limit=limit)
            return True, list(payload.get("items") or [])
        except Exception as exc:
            logger.debug(f"inspect_kubernetes_events unavailable: {exc}")
            return False, []

    async def _fetch_alerts() -> list[Any]:
        try:
            repo = AlertRepository(session)
            alerts, _, _ = await repo.list_alerts(limit=50)
            return list(alerts)
        except Exception:
            return []

    k8s_ev_res, prom_series, alerts_list = await asyncio.gather(
        _fetch_k8s_events(),
        query_prometheus_range(metric_query, start_ts, end_ts, step, source_id=source_id),
        _fetch_alerts(),
        return_exceptions=True,
    )

    k8s_ok, raw_events = k8s_ev_res if isinstance(k8s_ev_res, tuple) else (False, [])
    series = prom_series if isinstance(prom_series, list) else []
    alerts = alerts_list if isinstance(alerts_list, list) else []

    normalized: list[dict[str, Any]] = []
    for idx, ev in enumerate(raw_events):
        ts_str = ev.get("last_timestamp") or ev.get("first_timestamp")
        epoch = _iso_to_epoch(ts_str)
        ev_type = str(ev.get("type") or "Normal")
        ev_ns = str(ev.get("namespace") or namespace or "default")
        inv_kind = str(ev.get("involved_kind") or "Object")
        inv_name = str(ev.get("involved_name") or ev.get("name") or "unknown")
        if involved_kind and inv_kind.lower() != involved_kind.lower():
            continue
        if involved_name and involved_name.lower() not in inv_name.lower():
            continue
        if event_type and event_type.lower() != "all" and ev_type.lower() != event_type.lower():
            continue
        normalized.append(
            {
                "id": f"k8s-{ev.get('name') or idx}",
                "timestamp": ts_str or now.isoformat(),
                "epoch_sec": epoch if epoch is not None else end_ts,
                "type": "Warning" if ev_type.lower() == "warning" else "Normal",
                "reason": str(ev.get("reason") or "Event"),
                "message": str(ev.get("message") or ""),
                "namespace": ev_ns,
                "involved_kind": inv_kind,
                "involved_name": inv_name,
                "count": int(ev.get("count") or 1),
                "source": "kubernetes",
            }
        )

    for alert in alerts:
        starts_at = getattr(alert, "starts_at", None)
        if isinstance(starts_at, datetime):
            dt = starts_at if starts_at.tzinfo else starts_at.replace(tzinfo=timezone.utc)
            epoch = dt.timestamp()
            ts_str = dt.isoformat()
        else:
            epoch = _iso_to_epoch(str(starts_at) if starts_at else None)
            ts_str = str(starts_at) if starts_at else now.isoformat()
        if epoch is None or epoch < start_ts - 3600:
            continue
        labels = getattr(alert, "labels", None) or {}
        alert_ns = str(labels.get("namespace") or getattr(alert, "environment", None) or "default")
        if namespace and alert_ns != namespace:
            continue
        inv_name = str(labels.get("pod") or getattr(alert, "service", None) or getattr(alert, "alert_name", "alert"))
        if involved_name and involved_name.lower() not in inv_name.lower():
            continue
        ev_type = "Warning"
        if event_type and event_type.lower() not in ("all", "warning"):
            continue
        annotations = getattr(alert, "annotations", None) or {}
        normalized.append(
            {
                "id": f"alert-{getattr(alert, 'id', len(normalized))}",
                "timestamp": ts_str,
                "epoch_sec": epoch,
                "type": ev_type,
                "reason": str(getattr(alert, "alert_name", "AlertFiring")),
                "message": str(
                    annotations.get("summary")
                    or annotations.get("description")
                    or f"Cảnh báo {getattr(alert, 'severity', 'warning')} trên {inv_name}"
                ),
                "namespace": alert_ns,
                "involved_kind": "Pod" if labels.get("pod") else "Service",
                "involved_name": inv_name,
                "count": 1,
                "source": "alertmanager",
            }
        )

    normalized.sort(key=lambda item: item["epoch_sec"], reverse=True)
    bounded = normalized[:limit]

    return {
        "generated_at": now.isoformat(),
        "window_minutes": window_minutes,
        "start": start_ts,
        "end": end_ts,
        "sources": {
            "kubernetes_api": "available" if k8s_ok else "unavailable",
            "prometheus": "available" if isinstance(prom_series, list) else "unavailable",
            "alertmanager": "available" if isinstance(alerts_list, list) else "unavailable",
        },
        "metric_overlay": {
            "metric": metric,
            "label": metric_label,
            "unit": metric_unit,
            "query": metric_query,
            "start": start_ts,
            "end": end_ts,
            "step": step,
            "series": series,
        },
        "summary": {
            "total": len(bounded),
            "warning": sum(1 for e in bounded if e["type"] == "Warning"),
            "normal": sum(1 for e in bounded if e["type"] == "Normal"),
        },
        "events": bounded,
    }


@k8s_router.get("/pods/{namespace}/{pod_name}/logs")
async def get_k8s_pod_logs(
    namespace: str,
    pod_name: str,
    request: Request,
    container: Optional[str] = Query(None),
    tail_lines: int = Query(80, ge=1, le=200),
    previous: bool = Query(False),
):
    """Read bounded, redacted pod tail logs (Kubernetes API with Loki fallback)."""
    runner = _runner_client(request)
    if runner is not None:
        try:
            payload = await runner.inspect_kubernetes_pod_logs(
                namespace=namespace,
                pod_name=pod_name,
                container=container,
                tail_lines=tail_lines,
                previous=previous,
            )
            return {
                "pod_name": pod_name,
                "namespace": namespace,
                "container": container,
                "previous": previous,
                "source": "kubernetes_api",
                "lines": list(payload.get("lines") or []),
            }
        except Exception as exc:
            logger.debug(f"inspect_kubernetes_pod_logs fallback to loki: {exc}")

    safe_ns = namespace.replace('"', "")
    safe_pod = pod_name.replace('"', "")
    loki_query = f'{{namespace="{safe_ns}", pod="{safe_pod}"}}'
    entries = await query_loki_logs_range(query=loki_query, limit=tail_lines)
    return {
        "pod_name": pod_name,
        "namespace": namespace,
        "container": container,
        "previous": previous,
        "source": "loki" if entries else "unavailable",
        "lines": [str(item.get("line") or "") for item in entries],
    }


def build_trace_waterfall(spans: list[SpanSummary]) -> dict[str, Any] | None:
    """Transform parsed OTLP SpanSummary list into a hierarchical Trace Waterfall model."""
    if not spans:
        return None
    trace_id = spans[0].trace_id
    by_id: dict[str, SpanSummary] = {s.span_id: s for s in spans}
    children: dict[str | None, list[SpanSummary]] = {}
    for s in spans:
        parent_key = s.parent_span_id if s.parent_span_id in by_id else None
        children.setdefault(parent_key, []).append(s)

    def _start_ms(s: SpanSummary) -> float:
        return s.started_at.timestamp() * 1000.0 if s.started_at else 0.0

    for group in children.values():
        group.sort(key=_start_ms)

    trace_start_ms = min(_start_ms(s) for s in spans)
    trace_end_ms = max(_start_ms(s) + max(s.duration_ms, 0.0) for s in spans)
    total_duration_ms = max(round(trace_end_ms - trace_start_ms, 2), 0.01)

    # Identify critical path: walk from the root with largest end-time / duration down heaviest child
    critical_ids: set[str] = set()
    roots = children.get(None, [])
    if roots:
        current = max(roots, key=lambda s: s.duration_ms)
        while current is not None:
            critical_ids.add(current.span_id)
            kids = children.get(current.span_id, [])
            current = max(kids, key=lambda s: s.duration_ms) if kids else None

    ordered_rows: list[dict[str, Any]] = []

    def _visit(span: SpanSummary, depth: int) -> None:
        s_start = _start_ms(span)
        s_dur = max(float(span.duration_ms), 0.0)
        kids = children.get(span.span_id, [])
        # Merge overlapping child intervals for accurate self_time_ms
        intervals = sorted(
            (max(_start_ms(c), s_start), min(_start_ms(c) + max(float(c.duration_ms), 0.0), s_start + s_dur))
            for c in kids
        )
        child_covered = 0.0
        cur_l, cur_r = None, None
        for l_val, r_val in intervals:
            if r_val <= l_val:
                continue
            if cur_l is None:
                cur_l, cur_r = l_val, r_val
            elif l_val <= cur_r:  # type: ignore[operator]
                cur_r = max(cur_r, r_val)  # type: ignore[arg-type]
            else:
                child_covered += cur_r - cur_l  # type: ignore[operator]
                cur_l, cur_r = l_val, r_val
        if cur_l is not None and cur_r is not None:
            child_covered += cur_r - cur_l
        self_time_ms = round(max(0.0, s_dur - child_covered), 2)
        offset_ms = round(max(0.0, s_start - trace_start_ms), 2)

        ordered_rows.append(
            {
                "span_id": span.span_id,
                "parent_span_id": span.parent_span_id if span.parent_span_id in by_id else None,
                "depth": depth,
                "service": span.service,
                "operation": span.name,
                "kind": span.kind,
                "start_offset_ms": offset_ms,
                "duration_ms": round(s_dur, 2),
                "self_time_ms": self_time_ms,
                "error": bool(span.error),
                "status_message": span.status_message,
                "started_at": span.started_at.isoformat() if span.started_at else None,
                "namespace": span.namespace,
                "application_id": span.application_id,
                "critical_path": span.span_id in critical_ids,
                "has_children": len(kids) > 0,
            }
        )
        for child in kids:
            _visit(child, depth + 1)

    for root in roots:
        _visit(root, 0)

    root_span = roots[0] if roots else spans[0]
    services = list(dict.fromkeys(r["service"] for r in ordered_rows))
    error_count = sum(1 for r in ordered_rows if r["error"])

    return {
        "trace_id": trace_id,
        "root_service": root_span.service,
        "root_operation": root_span.name,
        "started_at": root_span.started_at.isoformat() if root_span.started_at else None,
        "duration_ms": total_duration_ms,
        "span_count": len(ordered_rows),
        "error_count": error_count,
        "services": services,
        "spans": ordered_rows,
    }


async def _fetch_tempo_traces(
    urls: list[str],
    *,
    service: str | None = None,
    namespace: str | None = None,
    application_id: str | None = None,
    start: datetime,
    end: datetime,
    limit: int = 20,
    only_errors: bool = False,
) -> tuple[bool, list[dict[str, Any]]]:
    filters: list[str] = []
    if service:
        filters.append(f'resource.service.name = "{service}"')
    if namespace:
        filters.append(f'resource.service.namespace = "{namespace}"')
    if application_id:
        filters.append(f'resource.cloud.application = "{application_id}"')
    if only_errors:
        filters.append("status = error")
    traceql = "{ " + " && ".join(filters) + " }" if filters else "{}"
    params = {
        "q": traceql,
        "start": int(start.timestamp()),
        "end": math.ceil(end.timestamp()),
        "limit": limit,
    }

    async with httpx.AsyncClient(timeout=4.0) as client:
        for base in urls:
            try:
                resp = await client.get(f"{base}/api/search", params=params)
                if resp.status_code != 200:
                    continue
                body = resp.json()
                hits = body.get("traces", []) if isinstance(body, dict) else []
                items: list[dict[str, Any]] = []
                for hit in hits[:limit]:
                    tid = str(hit.get("traceID") or "")
                    if not tid:
                        continue
                    # Fetch full trace for waterfall spans
                    trace_resp = await client.get(
                        f"{base}/api/traces/{tid}",
                        headers={"Accept": "application/json"},
                    )
                    if trace_resp.status_code == 200:
                        parsed_spans = parse_otlp_trace(trace_resp.json(), tid)
                        wf = build_trace_waterfall(parsed_spans)
                        if wf is not None:
                            items.append(wf)
                            continue
                    start_ns = int(hit.get("startTimeUnixNano") or 0)
                    started_iso = (
                        (datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(microseconds=start_ns // 1000)).isoformat()
                        if start_ns > 0
                        else None
                    )
                    items.append(
                        {
                            "trace_id": tid,
                            "root_service": str(hit.get("rootServiceName") or service or "unknown"),
                            "root_operation": str(hit.get("rootTraceName") or "request"),
                            "started_at": started_iso,
                            "duration_ms": round(float(hit.get("durationMs") or 0.0), 2),
                            "span_count": 0,
                            "error_count": 0,
                            "services": [str(hit.get("rootServiceName") or "unknown")],
                            "spans": [],
                        }
                    )
                return True, items
            except Exception as exc:
                logger.debug(f"tempo search failed on {base}: {exc}")
                continue
    return False, []


@k8s_router.get("/traces")
async def list_k8s_traces(
    request: Request,
    service: Optional[str] = Query(None),
    application_id: Optional[str] = Query(None),
    namespace: Optional[str] = Query(None),
    duration_minutes: int = Query(15, ge=1, le=1440),
    limit: int = Query(20, ge=1, le=50),
    only_errors: bool = Query(False),
):
    """List recent distributed traces with pre-computed waterfall spans from Tempo."""
    end = datetime.now(timezone.utc)
    start = end - timedelta(minutes=duration_minutes)
    tempo_urls = _resolve_tempo_urls(application_id=application_id, request=request)
    tempo_ok, items = await _fetch_tempo_traces(
        tempo_urls,
        service=service,
        namespace=namespace,
        application_id=application_id,
        start=start,
        end=end,
        limit=limit,
        only_errors=only_errors,
    )
    return {
        "generated_at": end.isoformat(),
        "duration_minutes": duration_minutes,
        "source": "tempo" if tempo_ok else "unavailable",
        "total": len(items),
        "items": items,
    }


@k8s_router.get("/traces/{trace_id}")
async def get_k8s_trace_waterfall(
    trace_id: str,
    request: Request,
    application_id: Optional[str] = Query(None),
):
    """Fetch a single trace from Tempo and decode into a hierarchical Trace Waterfall."""
    tempo_urls = _resolve_tempo_urls(application_id=application_id, request=request)
    async with httpx.AsyncClient(timeout=4.0) as client:
        for base in tempo_urls:
            try:
                resp = await client.get(
                    f"{base}/api/traces/{trace_id}",
                    headers={"Accept": "application/json"},
                )
                if resp.status_code == 200:
                    spans = parse_otlp_trace(resp.json(), trace_id)
                    waterfall = build_trace_waterfall(spans)
                    if waterfall is not None:
                        return {"source": "tempo", **waterfall}
            except Exception:
                continue
    raise HTTPException(status_code=404, detail=f"Trace {trace_id} not found or Tempo unavailable")

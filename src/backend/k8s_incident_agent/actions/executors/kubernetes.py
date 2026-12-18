"""Typed Kubernetes mutations. Commands are never concatenated from model text."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from k8s_incident_agent.actions.domain import TargetRef
from k8s_incident_agent.actions.executors.base import (
    ExecutorRejected,
    ExecutorRequest,
    ExecutorResult,
    bounded_identity,
    redact_executor_output,
)


_FAILED_PHASES = {"Failed"}
_FAILED_REASONS = {"Error", "Evicted", "CrashLoopBackOff", "OOMKilled", "NodeLost"}


class KubernetesActionExecutor:
    def __init__(self, apps_api: Any | None = None, core_api: Any | None = None) -> None:
        self._apps_api = apps_api
        self._core_api = core_api
        self._lazy_default = apps_api is None and core_api is None

    def _ensure_apis(self) -> None:
        if self._lazy_default:
            self._apps_api, self._core_api = _default_apis(None, None)
            self._lazy_default = False

    @property
    def apps_api(self) -> Any:
        self._ensure_apis()
        return self._apps_api

    @property
    def core_api(self) -> Any:
        self._ensure_apis()
        return self._core_api

    async def execute(self, request: ExecutorRequest) -> ExecutorResult:
        handlers = {
            "restart_workload": self._restart_workload,
            "scale_workload": self._scale_workload,
            "rollout_undo": self._rollout_undo,
            "patch_workload_image": self._patch_workload_image,
            "patch_service_target_port": self._patch_service_target_port,
            "patch_config_value": self._patch_config_value,
            "delete_failed_pod": self._delete_failed_pod,
        }
        handler = handlers.get(request.action_name)
        if handler is None:
            raise ExecutorRejected(f"unsupported kubernetes action {request.action_name!r}")
        if request.target is None:
            raise ExecutorRejected("kubernetes actions require a target")
        return await handler(request)

    async def _restart_workload(self, request: ExecutorRequest) -> ExecutorResult:
        stamp = datetime.now(timezone.utc).isoformat()
        body = {
            "spec": {
                "template": {
                    "metadata": {"annotations": {"aiops.its/restartedAt": stamp}}
                }
            }
        }
        patched = await self._patch_workload(request, body)
        return self._result(
            request,
            patched,
            changed_fields={"annotations.aiops.its/restartedAt": stamp},
        )

    async def _scale_workload(self, request: ExecutorRequest) -> ExecutorResult:
        replicas = int(request.arguments["replicas"])
        body = {
            "metadata": self._metadata_preconditions(request),
            "spec": {"replicas": replicas},
        }
        patched = await self._patch_workload_scale(request, body)
        return self._result(request, patched, changed_fields={"replicas": replicas})

    async def _rollout_undo(self, request: ExecutorRequest) -> ExecutorResult:
        target = _require_target(request)
        previous = await self._previous_replica_set(target)
        template = _model_dump(getattr(getattr(previous, "spec", None), "template", None))
        if not template:
            raise ExecutorRejected("previous replica set has no pod template")
        body = {"spec": {"template": template}}
        patched = await self._patch_workload(request, body)
        return self._result(request, patched, changed_fields={"rollout": "undo"})

    async def _patch_workload_image(self, request: ExecutorRequest) -> ExecutorResult:
        target = _require_target(request)
        image = str(request.arguments["image"])
        container = str(request.arguments.get("container") or target.resource_name)
        body = {
            "metadata": self._metadata_preconditions(request),
            "spec": {
                "template": {
                    "spec": {"containers": [{"name": container, "image": image}]}
                }
            },
        }
        patched = await self._patch_workload(request, body)
        return self._result(
            request, patched, changed_fields={"image": image, "container": container}
        )

    async def _patch_service_target_port(self, request: ExecutorRequest) -> ExecutorResult:
        target = _require_target(request)
        port = int(request.arguments["port"])
        current = await self.core_api.read_namespaced_service(
            name=target.resource_name, namespace=target.namespace
        )
        self._assert_identity(request, getattr(current, "metadata", None))
        ports = []
        for item in getattr(getattr(current, "spec", None), "ports", None) or []:
            ports.append(
                {
                    "name": getattr(item, "name", None),
                    "port": getattr(item, "port", port),
                    "targetPort": port,
                }
            )
        if not ports:
            ports = [{"port": port, "targetPort": port}]
        patched = await self.core_api.patch_namespaced_service(
            name=target.resource_name,
            namespace=target.namespace,
            body={
                "metadata": self._metadata_preconditions(request),
                "spec": {"ports": ports},
            },
        )
        return self._result(request, patched, changed_fields={"targetPort": port})

    async def _patch_config_value(self, request: ExecutorRequest) -> ExecutorResult:
        target = _require_target(request)
        key = str(request.arguments["key"])
        value = str(request.arguments["value"])
        current = await self.core_api.read_namespaced_config_map(
            name=target.resource_name, namespace=target.namespace
        )
        self._assert_identity(request, getattr(current, "metadata", None))
        patched = await self.core_api.patch_namespaced_config_map(
            name=target.resource_name,
            namespace=target.namespace,
            body={
                "metadata": self._metadata_preconditions(request),
                "data": {key: value},
            },
        )
        return self._result(request, patched, changed_fields={key: value})

    async def _delete_failed_pod(self, request: ExecutorRequest) -> ExecutorResult:
        target = _require_target(request)
        pod_name = str(request.arguments.get("pod_name") or target.resource_name)
        current = await self.core_api.read_namespaced_pod(
            name=pod_name, namespace=target.namespace
        )
        self._assert_identity(request, getattr(current, "metadata", None))
        if not _pod_is_failed(current):
            raise ExecutorRejected("pod is not failed")
        deleted = await self.core_api.delete_namespaced_pod(
            name=pod_name, namespace=target.namespace
        )
        return self._result(
            request,
            deleted,
            changed_fields={"deleted": pod_name},
            identity_name=pod_name,
            kind="Pod",
        )

    async def inspect_workloads(self, **kwargs: Any) -> dict[str, Any]:
        namespace = str(kwargs.get("namespace") or "")
        limit = min(max(int(kwargs.get("limit") or 20), 1), 200)
        items: list[dict[str, Any]] = []
        if self.apps_api is not None:
            # Deployments
            list_dep = (
                getattr(self.apps_api, "list_namespaced_deployment", None)
                if namespace
                else getattr(self.apps_api, "list_deployment_for_all_namespaces", None)
            )
            if list_dep is not None:
                listed = await (list_dep(namespace=namespace) if namespace else list_dep())
                for item in getattr(listed, "items", None) or []:
                    items.append(_serialize_workload("Deployment", item, namespace))
            # StatefulSets
            list_sts = (
                getattr(self.apps_api, "list_namespaced_stateful_set", None)
                if namespace
                else getattr(self.apps_api, "list_stateful_set_for_all_namespaces", None)
            )
            if list_sts is not None:
                try:
                    listed_sts = await (list_sts(namespace=namespace) if namespace else list_sts())
                    for item in getattr(listed_sts, "items", None) or []:
                        items.append(_serialize_workload("StatefulSet", item, namespace))
                except Exception:
                    pass
            # DaemonSets
            list_ds = (
                getattr(self.apps_api, "list_namespaced_daemon_set", None)
                if namespace
                else getattr(self.apps_api, "list_daemon_set_for_all_namespaces", None)
            )
            if list_ds is not None:
                try:
                    listed_ds = await (list_ds(namespace=namespace) if namespace else list_ds())
                    for item in getattr(listed_ds, "items", None) or []:
                        items.append(_serialize_workload("DaemonSet", item, namespace))
                except Exception:
                    pass
        return redact_executor_output({"items": items[:limit]})

    async def inspect_pods(self, **kwargs: Any) -> dict[str, Any]:
        namespace = str(kwargs.get("namespace") or "")
        limit = min(max(int(kwargs.get("limit") or 50), 1), 200)
        field_selector = kwargs.get("field_selector")
        label_selector = kwargs.get("label_selector")
        items: list[dict[str, Any]] = []
        if self.core_api is not None:
            list_pods = (
                getattr(self.core_api, "list_namespaced_pod", None)
                if namespace
                else getattr(self.core_api, "list_pod_for_all_namespaces", None)
            )
            if list_pods is not None:
                call_args: dict[str, Any] = {}
                if namespace:
                    call_args["namespace"] = namespace
                if field_selector:
                    call_args["field_selector"] = field_selector
                if label_selector:
                    call_args["label_selector"] = label_selector
                listed = await list_pods(**call_args)
                for pod in getattr(listed, "items", None) or []:
                    items.append(_serialize_pod(pod, namespace))
        return redact_executor_output({"items": items[:limit]})

    async def inspect_nodes(self, **kwargs: Any) -> dict[str, Any]:
        limit = min(max(int(kwargs.get("limit") or 50), 1), 200)
        items: list[dict[str, Any]] = []
        if self.core_api is not None:
            list_node = getattr(self.core_api, "list_node", None)
            if list_node is not None:
                listed = await list_node()
                for node in getattr(listed, "items", None) or []:
                    items.append(_serialize_node(node))
        return redact_executor_output({"items": items[:limit]})

    async def inspect_pod_logs(self, **kwargs: Any) -> dict[str, Any]:
        namespace = str(kwargs.get("namespace") or "")
        pod_name = str(kwargs.get("pod_name") or kwargs.get("name") or "")
        container = kwargs.get("container")
        tail_lines = min(max(int(kwargs.get("tail_lines") or 80), 1), 200)
        previous = bool(kwargs.get("previous", False))
        if not pod_name:
            raise ExecutorRejected("pod_name is required")
        if self.core_api is None:
            return {"pod_name": pod_name, "namespace": namespace, "lines": []}
        read_log = getattr(self.core_api, "read_namespaced_pod_log", None)
        if read_log is None:
            return {"pod_name": pod_name, "namespace": namespace, "lines": []}
        call_args: dict[str, Any] = {
            "name": pod_name,
            "namespace": namespace,
            "tail_lines": tail_lines,
            "previous": previous,
        }
        if container:
            call_args["container"] = str(container)
        raw = await read_log(**call_args)
        text = raw if isinstance(raw, str) else str(raw or "")
        lines = text.splitlines()[-tail_lines:]
        return redact_executor_output(
            {
                "pod_name": pod_name,
                "namespace": namespace,
                "container": container,
                "tail_lines": tail_lines,
                "previous": previous,
                "lines": lines,
            }
        )

    async def inspect_events(self, **kwargs: Any) -> dict[str, Any]:
        namespace = str(kwargs.get("namespace") or "")
        limit = min(max(int(kwargs.get("limit") or 20), 1), 200)
        field_selector = kwargs.get("field_selector")
        items: list[dict[str, Any]] = []
        if self.core_api is not None:
            list_ev = (
                getattr(self.core_api, "list_namespaced_event", None)
                if namespace
                else getattr(self.core_api, "list_event_for_all_namespaces", None)
            )
            if list_ev is not None:
                call_args: dict[str, Any] = {}
                if namespace:
                    call_args["namespace"] = namespace
                if field_selector:
                    call_args["field_selector"] = field_selector
                listed = await list_ev(**call_args)
                for item in getattr(listed, "items", None) or []:
                    metadata = getattr(item, "metadata", None)
                    involved = getattr(item, "involved_object", None)
                    last_ts = _iso_timestamp(
                        getattr(item, "last_timestamp", None)
                        or getattr(item, "event_time", None)
                        or getattr(metadata, "creation_timestamp", None)
                    )
                    first_ts = _iso_timestamp(
                        getattr(item, "first_timestamp", None)
                        or getattr(item, "event_time", None)
                        or getattr(metadata, "creation_timestamp", None)
                    )
                    items.append(
                        {
                            "type": getattr(item, "type", None),
                            "reason": getattr(item, "reason", None),
                            "message": getattr(item, "message", None),
                            "name": getattr(metadata, "name", None),
                            "namespace": getattr(metadata, "namespace", None) or namespace,
                            "count": getattr(item, "count", None),
                            "involved_kind": getattr(involved, "kind", None),
                            "involved_name": getattr(involved, "name", None),
                            "first_timestamp": first_ts,
                            "last_timestamp": last_ts,
                        }
                    )
        items.sort(key=lambda ev: ev.get("last_timestamp") or "", reverse=True)
        return redact_executor_output({"items": items[:limit]})

    async def inspect_service(self, **kwargs: Any) -> dict[str, Any]:
        namespace = str(kwargs.get("namespace") or "")
        name = str(kwargs.get("name") or "")
        if self.core_api is None:
            return {"name": name, "namespace": namespace, "ports": []}
        current = await self.core_api.read_namespaced_service(name=name, namespace=namespace)
        spec = getattr(current, "spec", None)
        ports = []
        for item in getattr(spec, "ports", None) or []:
            ports.append(
                {
                    "name": getattr(item, "name", None),
                    "port": getattr(item, "port", None),
                    "targetPort": getattr(item, "target_port", None),
                }
            )
        return redact_executor_output(
            {
                "name": name,
                "namespace": namespace,
                "ports": ports,
                "selector": getattr(spec, "selector", None),
            }
        )

    async def _patch_workload(self, request: ExecutorRequest, body: dict[str, Any]) -> Any:
        target = _require_target(request)
        kind = _workload_kind(request)
        if kind == "StatefulSet":
            return await self.apps_api.patch_namespaced_stateful_set(
                name=target.resource_name, namespace=target.namespace, body=body
            )
        return await self.apps_api.patch_namespaced_deployment(
            name=target.resource_name, namespace=target.namespace, body=body
        )

    async def _patch_workload_scale(self, request: ExecutorRequest, body: dict[str, Any]) -> Any:
        target = _require_target(request)
        kind = _workload_kind(request)
        if kind == "StatefulSet":
            return await self.apps_api.patch_namespaced_stateful_set_scale(
                name=target.resource_name, namespace=target.namespace, body=body
            )
        return await self.apps_api.patch_namespaced_deployment_scale(
            name=target.resource_name, namespace=target.namespace, body=body
        )

    async def _previous_replica_set(self, target: TargetRef) -> Any:
        list_fn = getattr(self.apps_api, "list_namespaced_replica_set", None)
        if list_fn is None:
            raise ExecutorRejected("rollout undo requires replica set listing")
        listed = await list_fn(namespace=target.namespace)
        items = list(getattr(listed, "items", None) or [])
        revisions: list[tuple[int, Any]] = []
        for item in items:
            annotations = getattr(getattr(item, "metadata", None), "annotations", None) or {}
            try:
                revision = int(annotations.get("deployment.kubernetes.io/revision", "0"))
            except (TypeError, ValueError):
                revision = 0
            revisions.append((revision, item))
        revisions.sort(key=lambda pair: pair[0])
        if len(revisions) < 2:
            raise ExecutorRejected("no previous replica set revision")
        return revisions[-2][1]

    def _metadata_preconditions(self, request: ExecutorRequest) -> dict[str, str]:
        metadata: dict[str, str] = {}
        version = request.preconditions.get("resource_version")
        if version is not None:
            metadata["resourceVersion"] = str(version)
        if request.target is not None and request.target.resource_uid:
            metadata["uid"] = request.target.resource_uid
        return metadata

    def _assert_identity(self, request: ExecutorRequest, metadata: Any) -> None:
        if metadata is None:
            return
        uid = getattr(metadata, "uid", None)
        if request.target and request.target.resource_uid and uid not in {
            None,
            request.target.resource_uid,
        }:
            raise ExecutorRejected("target uid mismatch")
        expected = request.preconditions.get("resource_version")
        observed = getattr(metadata, "resource_version", None) or getattr(
            metadata, "resourceVersion", None
        )
        if expected is not None and observed is not None and str(observed) != str(expected):
            raise ExecutorRejected("resource version mismatch")

    def _result(
        self,
        request: ExecutorRequest,
        resource: Any,
        *,
        changed_fields: dict[str, Any],
        identity_name: str | None = None,
        kind: str | None = None,
    ) -> ExecutorResult:
        target = _require_target(request)
        metadata = getattr(resource, "metadata", None)
        generation = getattr(metadata, "generation", None) if metadata is not None else None
        after = None
        if metadata is not None:
            after = getattr(metadata, "resource_version", None) or getattr(
                metadata, "resourceVersion", None
            )
        before = request.preconditions.get("resource_version")
        identity = bounded_identity(
            kind=kind or target.resource_kind,
            name=identity_name or target.resource_name,
            namespace=target.namespace,
            uid=getattr(metadata, "uid", None) if metadata is not None else target.resource_uid,
        )
        return ExecutorResult(
            changed=True,
            identity=identity,
            generation=generation,
            changed_fields=redact_executor_output(changed_fields),
            resource_version_before=str(before) if before is not None else None,
            resource_version_after=str(after) if after is not None else None,
            output=redact_executor_output({"identity": identity, "changed_fields": changed_fields}),
        )


def _require_target(request: ExecutorRequest) -> TargetRef:
    if request.target is None:
        raise ExecutorRejected("kubernetes actions require a target")
    return request.target


def _workload_kind(request: ExecutorRequest) -> str:
    target = _require_target(request)
    return str(request.arguments.get("workload_kind") or target.resource_kind)


def _pod_is_failed(pod: Any) -> bool:
    status = getattr(pod, "status", None)
    if status is None:
        return False
    phase = getattr(status, "phase", None)
    reason = getattr(status, "reason", None)
    if phase in _FAILED_PHASES or reason in _FAILED_REASONS:
        return True
    for container in getattr(status, "container_statuses", None) or []:
        state = getattr(container, "state", None)
        waiting = getattr(state, "waiting", None) if state is not None else None
        terminated = getattr(state, "terminated", None) if state is not None else None
        waiting_reason = getattr(waiting, "reason", None)
        terminated_reason = getattr(terminated, "reason", None)
        if waiting_reason in _FAILED_REASONS or terminated_reason in _FAILED_REASONS:
            return True
    return False


def _model_dump(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    if isinstance(value, dict):
        return value
    if hasattr(value, "to_dict"):
        dumped = value.to_dict()
        return dumped if isinstance(dumped, dict) else {}
    if hasattr(value, "model_dump"):
        dumped = value.model_dump()
        return dumped if isinstance(dumped, dict) else {}
    return {}


def _default_apis(apps_api: Any | None, core_api: Any | None) -> tuple[Any, Any]:
    from kubernetes_asyncio.client import AppsV1Api, CoreV1Api

    return apps_api or AppsV1Api(), core_api or CoreV1Api()


def _iso_timestamp(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        dt = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
        return dt.isoformat()
    if isinstance(value, str):
        return value
    return None


def _parse_cpu_millicores(raw: Any) -> float | None:
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    try:
        if text.endswith("n"):
            return round(float(text[:-1]) / 1_000_000, 2)
        if text.endswith("u"):
            return round(float(text[:-1]) / 1_000, 2)
        if text.endswith("m"):
            return round(float(text[:-1]), 2)
        return round(float(text) * 1000, 2)
    except ValueError:
        return None


def _parse_memory_mib(raw: Any) -> float | None:
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    units = (
        ("Ki", 1 / 1024),
        ("Mi", 1.0),
        ("Gi", 1024.0),
        ("Ti", 1024.0 * 1024.0),
        ("K", 1000 / (1024 * 1024)),
        ("M", 1_000_000 / (1024 * 1024)),
        ("G", 1_000_000_000 / (1024 * 1024)),
        ("T", 1_000_000_000_000 / (1024 * 1024)),
    )
    try:
        for suffix, factor in units:
            if text.endswith(suffix):
                return round(float(text[: -len(suffix)]) * factor, 2)
        return round(float(text) / (1024 * 1024), 2)
    except ValueError:
        return None


def _serialize_workload(kind: str, item: Any, fallback_namespace: str) -> dict[str, Any]:
    metadata = getattr(item, "metadata", None)
    spec = getattr(item, "spec", None)
    status = getattr(item, "status", None)
    template_spec = getattr(getattr(spec, "template", None), "spec", None)
    containers = getattr(template_spec, "containers", None) or []
    images = [getattr(c, "image", None) for c in containers if getattr(c, "image", None)]
    if kind == "DaemonSet":
        replicas = getattr(status, "desired_number_scheduled", None)
        ready_replicas = getattr(status, "number_ready", None)
        available_replicas = getattr(status, "number_available", None)
        updated_replicas = getattr(status, "updated_number_scheduled", None)
    else:
        replicas = getattr(spec, "replicas", None)
        ready_replicas = getattr(status, "ready_replicas", None)
        available_replicas = getattr(status, "available_replicas", None)
        updated_replicas = getattr(status, "updated_replicas", None)
    return {
        "kind": kind,
        "name": getattr(metadata, "name", None),
        "namespace": getattr(metadata, "namespace", None) or fallback_namespace,
        "uid": getattr(metadata, "uid", None),
        "resource_version": getattr(metadata, "resource_version", None),
        "generation": getattr(metadata, "generation", None),
        "replicas": replicas,
        "ready_replicas": ready_replicas,
        "available_replicas": available_replicas,
        "updated_replicas": updated_replicas,
        "images": images,
        "created_at": _iso_timestamp(getattr(metadata, "creation_timestamp", None)),
    }


def _serialize_pod(pod: Any, fallback_namespace: str) -> dict[str, Any]:
    metadata = getattr(pod, "metadata", None)
    spec = getattr(pod, "spec", None)
    status = getattr(pod, "status", None)
    container_statuses = getattr(status, "container_statuses", None) or []
    spec_containers = getattr(spec, "containers", None) or []
    restarts = 0
    ready_count = 0
    reason = getattr(status, "reason", None)
    containers_out: list[dict[str, Any]] = []
    for cs in container_statuses:
        c_restarts = int(getattr(cs, "restart_count", 0) or 0)
        c_ready = bool(getattr(cs, "ready", False))
        restarts += c_restarts
        if c_ready:
            ready_count += 1
        c_state = getattr(cs, "state", None)
        waiting = getattr(c_state, "waiting", None) if c_state is not None else None
        terminated = getattr(c_state, "terminated", None) if c_state is not None else None
        running = getattr(c_state, "running", None) if c_state is not None else None
        c_reason = (
            getattr(waiting, "reason", None)
            or getattr(terminated, "reason", None)
            or ("Running" if running is not None else None)
        )
        if not reason and c_reason and c_reason != "Running":
            reason = c_reason
        containers_out.append(
            {
                "name": getattr(cs, "name", None),
                "image": getattr(cs, "image", None),
                "ready": c_ready,
                "restarts": c_restarts,
                "state": "waiting" if waiting else "terminated" if terminated else "running" if running else "unknown",
                "reason": c_reason,
            }
        )
    cpu_req = 0.0
    cpu_lim = 0.0
    mem_req = 0.0
    mem_lim = 0.0
    for sc in spec_containers:
        res = getattr(sc, "resources", None)
        reqs = getattr(res, "requests", None) or {}
        lims = getattr(res, "limits", None) or {}
        if isinstance(reqs, dict):
            cpu_req += _parse_cpu_millicores(reqs.get("cpu")) or 0.0
            mem_req += _parse_memory_mib(reqs.get("memory")) or 0.0
        if isinstance(lims, dict):
            cpu_lim += _parse_cpu_millicores(lims.get("cpu")) or 0.0
            mem_lim += _parse_memory_mib(lims.get("memory")) or 0.0
    total_containers = len(container_statuses) or len(spec_containers)
    phase = getattr(status, "phase", None) or "Unknown"
    return {
        "name": getattr(metadata, "name", None),
        "namespace": getattr(metadata, "namespace", None) or fallback_namespace,
        "phase": phase,
        "ready": total_containers > 0 and ready_count == total_containers and phase == "Running",
        "ready_containers": ready_count,
        "total_containers": total_containers,
        "restarts": restarts,
        "reason": reason,
        "node_name": getattr(spec, "node_name", None),
        "pod_ip": getattr(status, "pod_ip", None),
        "qos_class": getattr(status, "qos_class", None),
        "cpu_request_m": round(cpu_req, 1) if cpu_req else None,
        "cpu_limit_m": round(cpu_lim, 1) if cpu_lim else None,
        "memory_request_mi": round(mem_req, 1) if mem_req else None,
        "memory_limit_mi": round(mem_lim, 1) if mem_lim else None,
        "started_at": _iso_timestamp(getattr(status, "start_time", None)),
        "containers": containers_out,
    }


def _serialize_node(node: Any) -> dict[str, Any]:
    metadata = getattr(node, "metadata", None)
    status = getattr(node, "status", None)
    labels = getattr(metadata, "labels", None) or {}
    roles = [
        key.removeprefix("node-role.kubernetes.io/")
        for key in labels
        if key.startswith("node-role.kubernetes.io/")
    ]
    if not roles:
        roles = ["worker"]
    conditions_map: dict[str, str] = {}
    pressure: list[str] = []
    ready = False
    for cond in getattr(status, "conditions", None) or []:
        c_type = str(getattr(cond, "type", ""))
        c_status = str(getattr(cond, "status", ""))
        if c_type:
            conditions_map[c_type] = c_status
        if c_type == "Ready" and c_status == "True":
            ready = True
        if c_type.endswith("Pressure") and c_status == "True":
            pressure.append(c_type)
    capacity = getattr(status, "capacity", None) or {}
    allocatable = getattr(status, "allocatable", None) or {}
    node_info = getattr(status, "node_info", None)
    cpu_cap_m = _parse_cpu_millicores(capacity.get("cpu")) if isinstance(capacity, dict) else None
    cpu_alloc_m = _parse_cpu_millicores(allocatable.get("cpu")) if isinstance(allocatable, dict) else None
    return {
        "name": getattr(metadata, "name", None),
        "ready": ready,
        "roles": roles,
        "kubelet_version": getattr(node_info, "kubelet_version", None),
        "os_image": getattr(node_info, "os_image", None),
        "cpu_capacity_cores": round(cpu_cap_m / 1000, 2) if cpu_cap_m is not None else None,
        "cpu_allocatable_cores": round(cpu_alloc_m / 1000, 2) if cpu_alloc_m is not None else None,
        "memory_capacity_mi": _parse_memory_mib(capacity.get("memory")) if isinstance(capacity, dict) else None,
        "memory_allocatable_mi": _parse_memory_mib(allocatable.get("memory")) if isinstance(allocatable, dict) else None,
        "pods_capacity": int(capacity["pods"]) if isinstance(capacity, dict) and str(capacity.get("pods", "")).isdigit() else None,
        "pods_allocatable": int(allocatable["pods"]) if isinstance(allocatable, dict) and str(allocatable.get("pods", "")).isdigit() else None,
        "conditions": conditions_map,
        "pressure": pressure,
    }

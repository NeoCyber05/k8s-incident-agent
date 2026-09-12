"""Typed Kubernetes mutations. Commands are never concatenated from model text."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from aiops_its.actions.domain import TargetRef
from aiops_its.actions.executors.base import (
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
        limit = int(kwargs.get("limit") or 20)
        items: list[dict[str, Any]] = []
        if self.apps_api is not None:
            listed = await self.apps_api.list_namespaced_deployment(namespace=namespace)
            for item in getattr(listed, "items", None) or []:
                metadata = getattr(item, "metadata", None)
                spec = getattr(item, "spec", None)
                status = getattr(item, "status", None)
                items.append(
                    {
                        "kind": "Deployment",
                        "name": getattr(metadata, "name", None),
                        "namespace": getattr(metadata, "namespace", namespace),
                        "uid": getattr(metadata, "uid", None),
                        "resource_version": getattr(metadata, "resource_version", None),
                        "generation": getattr(metadata, "generation", None),
                        "replicas": getattr(spec, "replicas", None),
                        "ready_replicas": getattr(status, "ready_replicas", None),
                    }
                )
        return redact_executor_output({"items": items[:limit]})

    async def inspect_events(self, **kwargs: Any) -> dict[str, Any]:
        namespace = str(kwargs.get("namespace") or "")
        limit = int(kwargs.get("limit") or 20)
        field_selector = kwargs.get("field_selector")
        items: list[dict[str, Any]] = []
        if self.core_api is not None:
            listed = await self.core_api.list_namespaced_event(
                namespace=namespace, field_selector=field_selector
            )
            for item in getattr(listed, "items", None) or []:
                metadata = getattr(item, "metadata", None)
                items.append(
                    {
                        "type": getattr(item, "type", None),
                        "reason": getattr(item, "reason", None),
                        "message": getattr(item, "message", None),
                        "name": getattr(metadata, "name", None),
                        "count": getattr(item, "count", None),
                    }
                )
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

"""Bounded Kubernetes observation tools. These never mutate resources."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from k8s_incident_agent.actions.executors.base import redact_executor_output
from k8s_incident_agent.agent.tools.base import AgentTool, ToolResult
from k8s_incident_agent.rca.evidence import redact_sensitive_text

_ALLOWED_FIELD_SELECTORS = {
    "metadata.name",
    "metadata.namespace",
    "status.phase",
    "spec.nodeName",
    "involvedObject.kind",
    "involvedObject.name",
    "involvedObject.namespace",
    "type",
}


class _StrictArgs(BaseModel):
    model_config = ConfigDict(extra="ignore")


def _validate_field_selector(value: str | None) -> str | None:
    if value is None or value == "":
        return None
    for part in value.split(","):
        field = part.split("=", 1)[0].strip()
        if field not in _ALLOWED_FIELD_SELECTORS:
            raise ValueError(f"field selector {field!r} is not allowlisted")
    return value


class InspectKubernetesWorkloadsArgs(_StrictArgs):
    limit: int = Field(default=20, ge=1, le=100)
    field_selector: str | None = None

    @field_validator("field_selector")
    @classmethod
    def _selector(cls, value: str | None) -> str | None:
        return _validate_field_selector(value)


class InspectKubernetesEventsArgs(_StrictArgs):
    limit: int = Field(default=20, ge=1, le=100)
    field_selector: str | None = None

    @field_validator("field_selector")
    @classmethod
    def _selector(cls, value: str | None) -> str | None:
        return _validate_field_selector(value)


class InspectKubernetesServiceArgs(_StrictArgs):
    name: str = Field(min_length=1, max_length=253)


class InspectKubernetesPodsArgs(_StrictArgs):
    limit: int = Field(default=50, ge=1, le=200)
    field_selector: str | None = None
    label_selector: str | None = Field(default=None, max_length=256)

    @field_validator("field_selector")
    @classmethod
    def _selector(cls, value: str | None) -> str | None:
        return _validate_field_selector(value)


class InspectKubernetesNodesArgs(_StrictArgs):
    limit: int = Field(default=50, ge=1, le=100)


class InspectKubernetesPodLogsArgs(_StrictArgs):
    pod_name: str = Field(min_length=1, max_length=253)
    container: str | None = Field(default=None, max_length=128)
    tail_lines: int = Field(default=80, ge=1, le=200)
    previous: bool = False


def _sanitize(value: Any) -> Any:
    redacted = redact_executor_output(value)
    if isinstance(redacted, str):
        return redact_sensitive_text(redacted)
    if isinstance(redacted, dict):
        return {key: _sanitize(item) for key, item in redacted.items()}
    if isinstance(redacted, list):
        return [_sanitize(item) for item in redacted]
    return redacted


class InspectKubernetesWorkloadsTool(AgentTool):
    name = "inspect_kubernetes_workloads"
    description = (
        "Inspect current Kubernetes workloads in an allowlisted namespace. "
        "Returns bounded replica, generation, and readiness fields."
    )
    args_schema = InspectKubernetesWorkloadsArgs

    def __init__(
        self,
        runner_client: Any,
        context: Any | None = None,
        cluster: str = "kind-kind",
        namespace: str = "default",
    ) -> None:
        self.runner_client = runner_client
        self.context = context
        self.cluster = cluster
        self.namespace = namespace

    async def execute(self, **kwargs: Any) -> ToolResult:
        cluster = kwargs.pop("cluster", None) or (self.context.cluster if self.context else self.cluster)
        namespace = kwargs.pop("namespace", None) or (self.context.namespace if self.context else self.namespace)
        call_kwargs = dict(kwargs)
        call_kwargs["cluster"] = cluster
        call_kwargs["namespace"] = namespace
        payload = _sanitize(await self.runner_client.inspect_kubernetes_workloads(**call_kwargs))
        items = list(payload.get("items") or [])[: int(kwargs.get("limit") or 20)]
        return ToolResult(
            status="success" if items else "empty",
            summary=f"Found {len(items)} workload(s) in {namespace}.",
            data={"items": items, "cluster": cluster, "namespace": namespace},
        )


class InspectKubernetesEventsTool(AgentTool):
    name = "inspect_kubernetes_events"
    description = (
        "Inspect recent Kubernetes events in an allowlisted namespace. "
        "Output is bounded and redacted."
    )
    args_schema = InspectKubernetesEventsArgs

    def __init__(
        self,
        runner_client: Any,
        context: Any | None = None,
        cluster: str = "kind-kind",
        namespace: str = "default",
    ) -> None:
        self.runner_client = runner_client
        self.context = context
        self.cluster = cluster
        self.namespace = namespace

    async def execute(self, **kwargs: Any) -> ToolResult:
        limit = int(kwargs.get("limit") or 20)
        cluster = kwargs.pop("cluster", None) or (self.context.cluster if self.context else self.cluster)
        namespace = kwargs.pop("namespace", None) or (self.context.namespace if self.context else self.namespace)
        call_kwargs = dict(kwargs)
        call_kwargs["cluster"] = cluster
        call_kwargs["namespace"] = namespace
        payload = _sanitize(await self.runner_client.inspect_kubernetes_events(**call_kwargs))
        items = list(payload.get("items") or [])[:limit]
        return ToolResult(
            status="success" if items else "empty",
            summary=f"Found {len(items)} event(s) in {namespace}.",
            data={"items": items, "cluster": cluster, "namespace": namespace},
        )


class InspectKubernetesServiceTool(AgentTool):
    name = "inspect_kubernetes_service"
    description = "Inspect a Kubernetes Service's ports, selectors, and endpoints."
    args_schema = InspectKubernetesServiceArgs

    def __init__(
        self,
        runner_client: Any,
        context: Any | None = None,
        cluster: str = "kind-kind",
        namespace: str = "default",
    ) -> None:
        self.runner_client = runner_client
        self.context = context
        self.cluster = cluster
        self.namespace = namespace

    async def execute(self, **kwargs: Any) -> ToolResult:
        cluster = kwargs.pop("cluster", None) or (self.context.cluster if self.context else self.cluster)
        namespace = kwargs.pop("namespace", None) or (self.context.namespace if self.context else self.namespace)
        call_kwargs = dict(kwargs)
        call_kwargs["cluster"] = cluster
        call_kwargs["namespace"] = namespace
        payload = _sanitize(await self.runner_client.inspect_kubernetes_service(**call_kwargs))
        return ToolResult(
            status="success",
            summary=f"Inspected service {kwargs.get('name')} in {namespace}.",
            data=payload if isinstance(payload, dict) else {"service": payload},
        )


class InspectKubernetesPodsTool(AgentTool):
    name = "inspect_kubernetes_pods"
    description = (
        "Inspect Kubernetes pods in an allowlisted namespace, including readiness, restarts, "
        "container waiting/terminated reasons (e.g. CrashLoopBackOff, OOMKilled), and resource requests."
    )
    args_schema = InspectKubernetesPodsArgs

    def __init__(
        self,
        runner_client: Any,
        context: Any | None = None,
        cluster: str = "kind-kind",
        namespace: str = "default",
    ) -> None:
        self.runner_client = runner_client
        self.context = context
        self.cluster = cluster
        self.namespace = namespace

    async def execute(self, **kwargs: Any) -> ToolResult:
        limit = int(kwargs.get("limit") or 50)
        cluster = kwargs.pop("cluster", None) or (self.context.cluster if self.context else self.cluster)
        namespace = kwargs.pop("namespace", None) or (self.context.namespace if self.context else self.namespace)
        call_kwargs = dict(kwargs)
        call_kwargs["cluster"] = cluster
        call_kwargs["namespace"] = namespace
        payload = _sanitize(await self.runner_client.inspect_kubernetes_pods(**call_kwargs))
        items = list(payload.get("items") or [])[:limit]
        unhealthy = sum(1 for pod in items if not pod.get("ready"))
        return ToolResult(
            status="success" if items else "empty",
            summary=f"Found {len(items)} pod(s) in {namespace} ({unhealthy} not ready).",
            data={"items": items, "cluster": cluster, "namespace": namespace},
        )


class InspectKubernetesNodesTool(AgentTool):
    name = "inspect_kubernetes_nodes"
    description = (
        "Inspect Kubernetes cluster nodes: readiness, roles, allocatable CPU/memory/pods, and pressure conditions."
    )
    args_schema = InspectKubernetesNodesArgs

    def __init__(
        self,
        runner_client: Any,
        context: Any | None = None,
        cluster: str = "kind-kind",
    ) -> None:
        self.runner_client = runner_client
        self.context = context
        self.cluster = cluster

    async def execute(self, **kwargs: Any) -> ToolResult:
        limit = int(kwargs.get("limit") or 50)
        cluster = kwargs.pop("cluster", None) or (self.context.cluster if self.context else self.cluster)
        call_kwargs = dict(kwargs)
        call_kwargs["cluster"] = cluster
        payload = _sanitize(await self.runner_client.inspect_kubernetes_nodes(**call_kwargs))
        items = list(payload.get("items") or [])[:limit]
        ready_nodes = sum(1 for node in items if node.get("ready"))
        return ToolResult(
            status="success" if items else "empty",
            summary=f"Found {len(items)} node(s) in {cluster} ({ready_nodes} Ready).",
            data={"items": items, "cluster": cluster},
        )


class InspectKubernetesPodLogsTool(AgentTool):
    name = "inspect_kubernetes_pod_logs"
    description = (
        "Read bounded, redacted tail logs from a Kubernetes pod container (supports previous terminated container)."
    )
    args_schema = InspectKubernetesPodLogsArgs

    def __init__(
        self,
        runner_client: Any,
        context: Any | None = None,
        cluster: str = "kind-kind",
        namespace: str = "default",
    ) -> None:
        self.runner_client = runner_client
        self.context = context
        self.cluster = cluster
        self.namespace = namespace

    async def execute(self, **kwargs: Any) -> ToolResult:
        cluster = kwargs.pop("cluster", None) or (self.context.cluster if self.context else self.cluster)
        namespace = kwargs.pop("namespace", None) or (self.context.namespace if self.context else self.namespace)
        call_kwargs = dict(kwargs)
        call_kwargs["cluster"] = cluster
        call_kwargs["namespace"] = namespace
        payload = _sanitize(await self.runner_client.inspect_kubernetes_pod_logs(**call_kwargs))
        lines = list(payload.get("lines") or [])
        return ToolResult(
            status="success" if lines else "empty",
            summary=f"Retrieved {len(lines)} log line(s) from pod {kwargs.get('pod_name')} in {namespace}.",
            data=payload if isinstance(payload, dict) else {"lines": lines},
        )

"""Internal-only action runner. Credentials stay in this process."""

from __future__ import annotations

import asyncio
import os
import secrets
from typing import Any

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from k8s_incident_agent.actions.domain import TargetRef
from k8s_incident_agent.actions.executors.base import (
    ExecutorRejected,
    ExecutorRequest,
    ExecutorResult,
    redact_executor_output,
)
from k8s_incident_agent.actions.registry import ActionNotRegistered, ActionRegistry, build_default_action_registry


class RunnerTarget(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cluster: str = Field(min_length=1, max_length=128)
    namespace: str = Field(min_length=1, max_length=128)
    resource_kind: str = Field(min_length=1, max_length=64)
    resource_name: str = Field(min_length=1, max_length=253)
    resource_uid: str | None = Field(default=None, max_length=128)


class ExecuteActionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action_name: str = Field(min_length=1, max_length=128)
    action_version: str = Field(default="1", min_length=1, max_length=32)
    target: RunnerTarget
    arguments: dict[str, Any] = Field(default_factory=dict)
    preconditions: dict[str, Any] = Field(default_factory=dict)
    timeout_seconds: float = Field(default=30.0, gt=0, le=120)
    session_namespace: str | None = None
    session_capabilities: list[str] = Field(default_factory=list)
    target_id: str | None = None


def create_action_runner_app(
    *,
    token: str | None = None,
    kubernetes_executor: Any | None = None,
    aiopslab_executor: Any | None = None,
    registry: ActionRegistry | None = None,
    load_kube: bool = False,
) -> FastAPI:
    app = FastAPI(title="k8s-incident-agent Action Runner", version="0.1.0")
    runner_token = token if token is not None else os.getenv("ACTION_RUNNER_TOKEN", "")
    action_registry = registry or build_default_action_registry()
    if load_kube and kubernetes_executor is None:
        try:
            from k8s_incident_agent.actions.executors.kubernetes import KubernetesActionExecutor

            kubernetes_executor = KubernetesActionExecutor()
        except Exception:
            kubernetes_executor = None
    if aiopslab_executor is None:
        try:
            from k8s_incident_agent.actions.executors.aiopslab import AIOpsLabActionExecutor
            from k8s_incident_agent.lab.runtime_client import AIOpsLabRuntimeClient
            from k8s_incident_agent.platform_kernel.config import settings

            aiopslab_executor = AIOpsLabActionExecutor(
                AIOpsLabRuntimeClient(settings.AIOPSLAB_RUNTIME_URL),
                registry=action_registry,
            )
        except Exception:
            aiopslab_executor = None
    executors = {
        "kubernetes": kubernetes_executor,
        "aiopslab": aiopslab_executor,
    }

    def _authorize(provided: str | None) -> None:
        if (
            not provided
            or not runner_token
            or not secrets.compare_digest(provided, runner_token)
        ):
            raise HTTPException(status_code=401, detail="action runner authentication failed")

    @app.get("/internal/v1/health")
    def health(x_action_runner_token: str | None = Header(default=None)) -> dict[str, str]:
        _authorize(x_action_runner_token)
        return {"status": "ok", "component": "k8s-incident-agent-action-runner"}

    @app.post("/internal/v1/observe/workloads")
    async def observe_workloads(
        body: dict[str, Any],
        x_action_runner_token: str | None = Header(default=None),
    ) -> dict[str, Any]:
        _authorize(x_action_runner_token)
        inspector = getattr(kubernetes_executor, "inspect_workloads", None)
        if inspector is None:
            raise HTTPException(status_code=503, detail="workload inspector unavailable")
        return redact_executor_output(await inspector(**body))

    @app.post("/internal/v1/observe/events")
    async def observe_events(
        body: dict[str, Any],
        x_action_runner_token: str | None = Header(default=None),
    ) -> dict[str, Any]:
        _authorize(x_action_runner_token)
        inspector = getattr(kubernetes_executor, "inspect_events", None)
        if inspector is None:
            raise HTTPException(status_code=503, detail="event inspector unavailable")
        return redact_executor_output(await inspector(**body))

    @app.post("/internal/v1/observe/service")
    async def observe_service(
        body: dict[str, Any],
        x_action_runner_token: str | None = Header(default=None),
    ) -> dict[str, Any]:
        _authorize(x_action_runner_token)
        inspector = getattr(kubernetes_executor, "inspect_service", None)
        if inspector is None:
            raise HTTPException(status_code=503, detail="service inspector unavailable")
        return redact_executor_output(await inspector(**body))

    @app.post("/internal/v1/observe/pods")
    async def observe_pods(
        body: dict[str, Any],
        x_action_runner_token: str | None = Header(default=None),
    ) -> dict[str, Any]:
        _authorize(x_action_runner_token)
        inspector = getattr(kubernetes_executor, "inspect_pods", None)
        if inspector is None:
            raise HTTPException(status_code=503, detail="pod inspector unavailable")
        return redact_executor_output(await inspector(**body))

    @app.post("/internal/v1/observe/nodes")
    async def observe_nodes(
        body: dict[str, Any],
        x_action_runner_token: str | None = Header(default=None),
    ) -> dict[str, Any]:
        _authorize(x_action_runner_token)
        inspector = getattr(kubernetes_executor, "inspect_nodes", None)
        if inspector is None:
            raise HTTPException(status_code=503, detail="node inspector unavailable")
        return redact_executor_output(await inspector(**body))

    @app.post("/internal/v1/observe/pod-logs")
    async def observe_pod_logs(
        body: dict[str, Any],
        x_action_runner_token: str | None = Header(default=None),
    ) -> dict[str, Any]:
        _authorize(x_action_runner_token)
        inspector = getattr(kubernetes_executor, "inspect_pod_logs", None)
        if inspector is None:
            raise HTTPException(status_code=503, detail="pod log inspector unavailable")
        try:
            return redact_executor_output(await inspector(**body))
        except ExecutorRejected as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.post("/internal/v1/actions/execute")
    async def execute(
        body: ExecuteActionBody,
        x_action_runner_token: str | None = Header(default=None),
    ) -> dict[str, Any]:
        _authorize(x_action_runner_token)
        try:
            definition = action_registry.get(body.action_name, body.action_version)
        except ActionNotRegistered as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        executor = executors.get(definition.executor_kind)
        if executor is None:
            raise HTTPException(
                status_code=503,
                detail={"code": "EXECUTOR_UNAVAILABLE", "message": definition.executor_kind},
            )
        try:
            definition.arguments_schema.model_validate(body.arguments)
        except Exception as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        request = ExecutorRequest(
            action_name=body.action_name,
            action_version=body.action_version,
            target=TargetRef(
                cluster=body.target.cluster,
                namespace=body.target.namespace,
                resource_kind=body.target.resource_kind,
                resource_name=body.target.resource_name,
                resource_uid=body.target.resource_uid,
            ),
            arguments=body.arguments,
            preconditions=body.preconditions,
            timeout_seconds=body.timeout_seconds,
            session_namespace=body.session_namespace,
            session_capabilities=tuple(body.session_capabilities),
            target_id=body.target_id,
        )
        try:
            result = await _run_with_timeout(executor.execute(request), body.timeout_seconds)
        except ExecutorRejected as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except TimeoutError as exc:
            raise HTTPException(
                status_code=504,
                detail={"code": "EXECUTION_TIMEOUT", "message": "action execution timed out"},
            ) from exc
        return _public_result(result)

    return app


async def _run_with_timeout(awaitable: Any, seconds: float) -> ExecutorResult:
    try:
        timeout_cm = asyncio.timeout
    except AttributeError:  # pragma: no cover - Python 3.10
        return await asyncio.wait_for(awaitable, timeout=seconds)
    try:
        async with timeout_cm(seconds):
            return await awaitable
    except TimeoutError:
        raise
    except asyncio.TimeoutError as exc:  # pragma: no cover
        raise TimeoutError(str(exc)) from exc


def _public_result(result: ExecutorResult) -> dict[str, Any]:
    return redact_executor_output(
        {
            "changed": result.changed,
            "identity": dict(result.identity),
            "generation": result.generation,
            "changed_fields": dict(result.changed_fields),
            "resource_version_before": result.resource_version_before,
            "resource_version_after": result.resource_version_after,
            "output": dict(result.output),
        }
    )


app = create_action_runner_app(load_kube=True)

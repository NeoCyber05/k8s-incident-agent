"""Authenticated client for the internal action runner."""

from __future__ import annotations

from typing import Any, Mapping

import httpx

from k8s_incident_agent.actions.executors.base import ExecutorRequest


class ActionRunnerError(RuntimeError):
    def __init__(self, message: str, *, code: str = "EXECUTOR_UNAVAILABLE") -> None:
        super().__init__(message)
        self.code = code


class ActionRunnerClient:
    def __init__(
        self,
        base_url: str,
        token: str,
        *,
        timeout_seconds: float = 30.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.timeout = httpx.Timeout(timeout_seconds)
        self.transport = transport

    async def inspect_kubernetes_workloads(self, **kwargs: Any) -> dict[str, Any]:
        return await self._post("/internal/v1/observe/workloads", kwargs)

    async def inspect_kubernetes_events(self, **kwargs: Any) -> dict[str, Any]:
        return await self._post("/internal/v1/observe/events", kwargs)

    async def inspect_kubernetes_service(self, **kwargs: Any) -> dict[str, Any]:
        return await self._post("/internal/v1/observe/service", kwargs)

    async def inspect_kubernetes_pods(self, **kwargs: Any) -> dict[str, Any]:
        return await self._post("/internal/v1/observe/pods", kwargs)

    async def inspect_kubernetes_nodes(self, **kwargs: Any) -> dict[str, Any]:
        return await self._post("/internal/v1/observe/nodes", kwargs)

    async def inspect_kubernetes_pod_logs(self, **kwargs: Any) -> dict[str, Any]:
        return await self._post("/internal/v1/observe/pod-logs", kwargs)

    async def execute(self, request: ExecutorRequest) -> dict[str, Any]:
        target = request.target
        if target is None:
            raise ActionRunnerError("execute requires a target", code="TARGET_NOT_FOUND")
        return await self._post(
            "/internal/v1/actions/execute",
            {
                "action_name": request.action_name,
                "action_version": request.action_version,
                "target": target.model_dump(mode="json"),
                "arguments": dict(request.arguments),
                "preconditions": dict(request.preconditions),
                "timeout_seconds": request.timeout_seconds,
                "session_namespace": request.session_namespace,
                "session_capabilities": list(request.session_capabilities),
                "target_id": request.target_id,
            },
        )

    async def _post(self, path: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        try:
            async with httpx.AsyncClient(
                timeout=self.timeout, transport=self.transport
            ) as client:
                response = await client.post(
                    f"{self.base_url}{path}",
                    json=dict(payload),
                    headers={"X-Action-Runner-Token": self.token},
                )
                response.raise_for_status()
                body = response.json()
        except httpx.TimeoutException as exc:
            raise ActionRunnerError("action runner timed out", code="EXECUTION_TIMEOUT") from exc
        except httpx.HTTPStatusError as exc:
            code = "EXECUTOR_UNAVAILABLE"
            if exc.response.status_code in {401, 403}:
                code = "POLICY_DENIED"
            elif exc.response.status_code == 422:
                code = "EXECUTION_FAILED"
            raise ActionRunnerError(
                f"action runner returned HTTP {exc.response.status_code}", code=code
            ) from exc
        except httpx.HTTPError as exc:
            raise ActionRunnerError("action runner is unreachable", code="EXECUTOR_UNAVAILABLE") from exc
        if not isinstance(body, dict):
            raise ActionRunnerError("action runner returned an invalid response")
        return body

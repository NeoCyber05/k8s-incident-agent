"""HTTP client for the isolated AIOpsLab Kubernetes runtime service."""

from __future__ import annotations

from typing import Any

import httpx


class AIOpsLabRuntimeError(RuntimeError):
    def __init__(self, message: str, *, code: str = "RUNTIME_UNAVAILABLE") -> None:
        super().__init__(message)
        self.code = code


class AIOpsLabRuntimeClient:
    def __init__(
        self,
        base_url: str,
        timeout_seconds: float = 10.0,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = httpx.Timeout(timeout_seconds)
        self.transport = transport

    async def start(self, problem_id: str) -> dict[str, Any]:
        return await self._request("POST", "/runtime/runs", json={"problem_id": problem_id})

    async def get(self, run_id: str) -> dict[str, Any]:
        return await self._request("GET", f"/runtime/runs/{run_id}")

    async def recover(self, run_id: str) -> dict[str, Any]:
        return await self._request("POST", f"/runtime/runs/{run_id}/recover")

    async def cancel(self, run_id: str) -> dict[str, Any]:
        return await self._request("POST", f"/runtime/runs/{run_id}/cancel")

    async def start_experiment(self, request: dict[str, Any]) -> dict[str, Any]:
        return await self._request("POST", "/runtime/experiments", json=request)

    async def get_experiment(self, lab_run_id: str) -> dict[str, Any]:
        return await self._request("GET", f"/runtime/experiments/{lab_run_id}")

    async def recover_experiment(self, lab_run_id: str) -> dict[str, Any]:
        return await self._request("POST", f"/runtime/experiments/{lab_run_id}/recover")

    async def cancel_experiment(self, lab_run_id: str) -> dict[str, Any]:
        return await self._request("POST", f"/runtime/experiments/{lab_run_id}/cancel")

    async def get_target_status(self, application_id: str) -> dict[str, Any]:
        return await self._request("GET", f"/runtime/applications/{application_id}")

    async def readiness(self) -> dict[str, Any]:
        return await self._request("GET", "/runtime/readiness")

    async def _request(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        try:
            async with httpx.AsyncClient(timeout=self.timeout, transport=self.transport) as client:
                response = await client.request(method, f"{self.base_url}{path}", **kwargs)
                response.raise_for_status()
                payload = response.json()
        except httpx.TimeoutException as exc:
            raise AIOpsLabRuntimeError("AIOpsLab runtime request timed out", code="RUNTIME_TIMEOUT") from exc
        except httpx.ConnectError as exc:
            raise AIOpsLabRuntimeError("AIOpsLab runtime is unreachable", code="RUNTIME_UNREACHABLE") from exc
        except httpx.HTTPStatusError as exc:
            code = "RUNTIME_AUTH_FAILED" if exc.response.status_code in {401, 403} else "RUNTIME_HTTP_ERROR"
            raise AIOpsLabRuntimeError(
                f"AIOpsLab runtime returned HTTP {exc.response.status_code}", code=code
            ) from exc
        except httpx.HTTPError as exc:
            raise AIOpsLabRuntimeError("AIOpsLab runtime request failed", code="RUNTIME_TRANSPORT_ERROR") from exc
        except ValueError as exc:
            raise AIOpsLabRuntimeError("AIOpsLab runtime returned invalid JSON", code="RUNTIME_INVALID_RESPONSE") from exc
        if not isinstance(payload, dict):
            raise AIOpsLabRuntimeError(
                "AIOpsLab runtime returned an invalid response", code="RUNTIME_INVALID_RESPONSE"
            )
        return payload

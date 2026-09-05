"""HTTP client for the isolated AIOpsLab Kubernetes runtime service."""

from __future__ import annotations

from typing import Any

import httpx


class AIOpsLabRuntimeError(RuntimeError):
    pass


class AIOpsLabRuntimeClient:
    def __init__(self, base_url: str, timeout_seconds: float = 10.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = httpx.Timeout(timeout_seconds)

    async def start(self, problem_id: str) -> dict[str, Any]:
        return await self._request("POST", "/runtime/runs", json={"problem_id": problem_id})

    async def get(self, run_id: str) -> dict[str, Any]:
        return await self._request("GET", f"/runtime/runs/{run_id}")

    async def recover(self, run_id: str) -> dict[str, Any]:
        return await self._request("POST", f"/runtime/runs/{run_id}/recover")

    async def cancel(self, run_id: str) -> dict[str, Any]:
        return await self._request("POST", f"/runtime/runs/{run_id}/cancel")

    async def _request(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                response = await client.request(method, f"{self.base_url}{path}", **kwargs)
                response.raise_for_status()
                payload = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise AIOpsLabRuntimeError(f"AIOpsLab runtime request failed: {type(exc).__name__}") from exc
        if not isinstance(payload, dict):
            raise AIOpsLabRuntimeError("AIOpsLab runtime returned an invalid response")
        return payload

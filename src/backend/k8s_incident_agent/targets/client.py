"""Runtime HTTP client for querying live target states."""

from __future__ import annotations

from typing import Any
import httpx

from k8s_incident_agent.platform_kernel.config import settings


class TargetRuntimeError(RuntimeError):
    """Runtime communication or data error."""


class TargetRuntimeClient:
    """Client for runtime application fleet inspection."""

    def __init__(
        self,
        base_url: str | None = None,
        timeout_seconds: float = 5.0,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = (base_url or getattr(settings, "AIOPSLAB_RUNTIME_URL", "http://127.0.0.1:8001")).rstrip("/")
        self.timeout = httpx.Timeout(timeout_seconds)
        self.transport = transport

    async def get_application(self, application_id: str) -> dict[str, Any]:
        """Fetch current observation for a specific application."""
        return await self._request("GET", f"/runtime/applications/{application_id}")

    async def list_applications(self) -> list[dict[str, Any]]:
        """Fetch current observations for all applications."""
        payload = await self._request("GET", "/runtime/applications")
        return list(payload.get("items") or [])

    async def get_readiness(self) -> dict[str, Any]:
        """Fetch runtime fleet readiness."""
        return await self._request("GET", "/runtime/readiness")

    async def _request(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        try:
            async with httpx.AsyncClient(timeout=self.timeout, transport=self.transport) as client:
                response = await client.request(method, f"{self.base_url}{path}", **kwargs)
                response.raise_for_status()
                payload = response.json()
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 404:
                return {}
            raise TargetRuntimeError(f"Runtime HTTP {exc.response.status_code}: {exc}") from exc
        except (httpx.HTTPError, ValueError) as exc:
            raise TargetRuntimeError(f"Failed to communicate with runtime: {exc}") from exc
        if not isinstance(payload, dict):
            raise TargetRuntimeError("Invalid payload received from runtime")
        return payload

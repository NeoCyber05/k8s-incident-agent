"""Server-side HTTP client for the Task-3 simulator session-ownership routes.

The simulator control token (``X-Simulator-Token``) never leaves the backend:
callers hand this client a token at construction time and the browser/UI never
sees it. Every mutating call maps HTTP failures onto an explicit machine
code so the IoT driver can react deliberately instead of guessing; a network
timeout is the one exception that stays *ambiguous* on purpose -- the
mutation may or may not have landed on the simulator side, so the caller must
reconcile with a follow-up ``status()`` call rather than assume either outcome.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import httpx

from aiops_its.lab.domain import RuntimeReceipt


class IotRuntimeError(RuntimeError):
    def __init__(self, message: str, *, code: str = "IOT_RUNTIME_UNAVAILABLE") -> None:
        super().__init__(message)
        self.code = code


class IotRuntimeAmbiguousError(IotRuntimeError):
    """A timeout left mutation state unknown; the caller must call status() to reconcile."""


_ERROR_CODE_BY_STATUS: dict[int, str] = {
    401: "IOT_RUNTIME_AUTH_FAILED",
    403: "IOT_RUNTIME_AUTH_FAILED",
    404: "IOT_RUNTIME_NOT_FOUND",
    409: "IOT_RUNTIME_CONFLICT",
}


def _parse_receipt(payload: dict[str, Any]) -> RuntimeReceipt:
    """``RuntimeReceipt`` is a strict model (no str->datetime coercion); parse first."""

    data = dict(payload)
    for key in ("fault_started_at", "recovered_at"):
        value = data.get(key)
        if isinstance(value, str):
            parsed = datetime.fromisoformat(value)
            data[key] = parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    return RuntimeReceipt.model_validate(data)


class IotRuntimeClient:
    def __init__(
        self,
        base_url: str,
        token: str = "",
        *,
        timeout_seconds: float = 10.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self._token = token
        self.timeout = httpx.Timeout(timeout_seconds)
        self.transport = transport

    async def start(
        self, run_id: str, scenario_name: str, target_id: str | None, ttl_seconds: int
    ) -> RuntimeReceipt:
        payload = await self._request(
            "POST",
            f"/sessions/{run_id}/start",
            json={"scenario_name": scenario_name, "target_id": target_id, "ttl_seconds": ttl_seconds},
        )
        return _parse_receipt(payload)

    async def status(self, run_id: str) -> RuntimeReceipt:
        payload = await self._request("GET", f"/sessions/{run_id}")
        return _parse_receipt(payload)

    async def owner(self) -> RuntimeReceipt | None:
        payload = await self._request("GET", "/session-owner")
        return _parse_receipt(payload) if payload is not None else None

    async def recover(self, run_id: str, generation: str) -> RuntimeReceipt:
        payload = await self._request(
            "POST", f"/sessions/{run_id}/recover", json={"generation": generation}
        )
        return _parse_receipt(payload)

    async def renew(self, run_id: str, generation: str, ttl_seconds: int) -> RuntimeReceipt:
        payload = await self._request(
            "POST",
            f"/sessions/{run_id}/renew",
            json={"generation": generation, "ttl_seconds": ttl_seconds},
        )
        return _parse_receipt(payload)

    async def release(self, run_id: str, generation: str) -> None:
        await self._request(
            "POST",
            f"/sessions/{run_id}/release",
            json={"generation": generation},
            expect_no_content=True,
        )

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json: dict[str, Any] | None = None,
        expect_no_content: bool = False,
    ) -> Any:
        headers = {"X-Simulator-Token": self._token} if self._token else {}
        try:
            async with httpx.AsyncClient(timeout=self.timeout, transport=self.transport) as client:
                response = await client.request(
                    method, f"{self.base_url}{path}", json=json, headers=headers
                )
                response.raise_for_status()
                if expect_no_content:
                    return None
                return response.json()
        except httpx.TimeoutException as exc:
            raise IotRuntimeAmbiguousError(
                "ITS simulator session request timed out; mutation state is unknown until "
                "reconciled via status()",
                code="IOT_RUNTIME_TIMEOUT",
            ) from exc
        except httpx.ConnectError as exc:
            raise IotRuntimeError("ITS simulator is unreachable", code="IOT_RUNTIME_UNREACHABLE") from exc
        except httpx.HTTPStatusError as exc:
            status_code = exc.response.status_code
            code = _ERROR_CODE_BY_STATUS.get(status_code, "IOT_RUNTIME_HTTP_ERROR")
            raise IotRuntimeError(f"ITS simulator returned HTTP {status_code}", code=code) from exc
        except httpx.HTTPError as exc:
            raise IotRuntimeError(
                "ITS simulator session request failed", code="IOT_RUNTIME_TRANSPORT_ERROR"
            ) from exc
        except ValueError as exc:
            raise IotRuntimeError(
                "ITS simulator returned invalid JSON", code="IOT_RUNTIME_INVALID_RESPONSE"
            ) from exc

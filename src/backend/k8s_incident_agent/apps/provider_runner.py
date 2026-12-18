"""Internal provider-runner service boundary.

The control plane owns installation state; this process is intentionally a
small, non-public service surface.  Provider execution is added behind the
same versioned endpoint as the bundle manager evolves.
"""

from __future__ import annotations

import hmac
import os
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

from k8s_incident_agent.providers.contracts import ProviderError, ProviderErrorCode
from k8s_incident_agent.providers.runner import ProviderRunnerProtocol
from k8s_incident_agent.providers.schemas import ProviderManifest


SERVICE_TOKEN = os.getenv("PROVIDER_RUNNER_TOKEN", "")
protocol = ProviderRunnerProtocol(SERVICE_TOKEN or "unset")
app = FastAPI(title="AIOps ITS Provider Runner", version=protocol.protocol_version)


class InstallRequest(BaseModel):
    archive_path: str = Field(min_length=1)
    manifest: ProviderManifest


class InvokeRequest(BaseModel):
    provider_id: str = Field(min_length=1)
    operation: str = Field(min_length=1)
    capability: str = ""
    input: dict[str, Any] = Field(default_factory=dict)
    context: dict[str, Any] = Field(default_factory=dict)
    timeout_seconds: float = Field(default=5.0, gt=0, le=120)


def _token_or_401(token: str | None) -> str:
    if not token or not SERVICE_TOKEN or not hmac.compare_digest(token, SERVICE_TOKEN):
        raise HTTPException(status_code=401, detail="provider runner authentication failed")
    return token


@app.get("/internal/v1/health")
def health(x_provider_runner_token: str | None = Header(default=None)) -> dict[str, str | bool]:
    token = _token_or_401(x_provider_runner_token)
    result = protocol.health(token, "provider-runner")
    return {"status": "ok", "protocol_version": protocol.protocol_version, "healthy": bool(result["healthy"])}


@app.post("/internal/v1/install", status_code=202)
def install(body: InstallRequest, x_provider_runner_token: str | None = Header(default=None)) -> dict[str, str]:
    token = _token_or_401(x_provider_runner_token)
    try:
        protocol.install(token, Path(body.archive_path), body.manifest)
    except ProviderError as exc:
        raise HTTPException(status_code=409, detail={"code": exc.code.value, "message": str(exc)}) from exc
    return {"status": "accepted", "provider_id": body.manifest.provider_id, "version": body.manifest.version}


@app.post("/internal/v1/invoke")
def invoke(body: InvokeRequest, x_provider_runner_token: str | None = Header(default=None)) -> Any:
    token = _token_or_401(x_provider_runner_token)
    try:
        return protocol.invoke(
            token,
            body.provider_id,
            body.operation,
            body.input,
            body.context,
            timeout_seconds=body.timeout_seconds,
            capability=body.capability,
        )
    except ProviderError as exc:
        status_code = 504 if exc.code.value == "timeout" else 502
        raise HTTPException(status_code=status_code, detail={"code": exc.code.value, "message": str(exc)}) from exc

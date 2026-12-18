from __future__ import annotations

from unittest.mock import AsyncMock

import httpx
import pytest

from k8s_incident_agent.actions.executors.base import ExecutorResult
from k8s_incident_agent.apps.action_runner import create_action_runner_app

TOKEN = "action-runner-token-test"
REQUEST = {
    "action_name": "scale_workload",
    "action_version": "1",
    "target": {
        "cluster": "primary",
        "namespace": "payments",
        "resource_kind": "Deployment",
        "resource_name": "api",
    },
    "arguments": {"replicas": 3},
    "preconditions": {"resource_version": "91"},
}


@pytest.fixture
def kubernetes_executor():
    executor = AsyncMock()
    executor.execute = AsyncMock(
        return_value=ExecutorResult(
            changed=True,
            identity={"kind": "Deployment", "name": "api", "namespace": "payments"},
            generation=4,
            changed_fields={"replicas": 3},
            output={"token": "super-secret"},
        )
    )
    return executor


@pytest.fixture
def app(kubernetes_executor):
    return create_action_runner_app(
        token=TOKEN, kubernetes_executor=kubernetes_executor
    )


@pytest.fixture
async def client(app):
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as test_client:
        yield test_client


@pytest.fixture
def token():
    return TOKEN


@pytest.mark.asyncio
async def test_runner_rejects_missing_internal_token(client):
    response = await client.post("/internal/v1/actions/execute", json=REQUEST)
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_runner_rejects_wrong_internal_token(client):
    response = await client.post(
        "/internal/v1/actions/execute",
        headers={"X-Action-Runner-Token": "wrong-token"},
        json=REQUEST,
    )
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_runner_dispatches_only_registered_action(client, token):
    response = await client.post(
        "/internal/v1/actions/execute",
        headers={"X-Action-Runner-Token": token},
        json={**REQUEST, "action_name": "unknown"},
    )
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_runner_executes_registered_action_and_redacts_output(client, token, kubernetes_executor):
    response = await client.post(
        "/internal/v1/actions/execute",
        headers={"X-Action-Runner-Token": token},
        json=REQUEST,
    )
    assert response.status_code == 200
    body = response.json()
    assert body["changed"] is True
    assert body["output"]["token"] == "[REDACTED]"
    kubernetes_executor.execute.assert_awaited_once()

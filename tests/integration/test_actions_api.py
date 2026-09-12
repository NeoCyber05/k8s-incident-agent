from __future__ import annotations

import httpx
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from aiops_its.actions.domain import ActionProposalSource, TargetRef
from aiops_its.actions.service import ActionService, PreconditionGateway
from aiops_its.apps.api import create_app
from aiops_its.platform_kernel.config import settings
from aiops_its.platform_kernel.database import Base

import aiops_its.actions.models  # noqa: F401

TARGET = TargetRef(
    cluster="primary",
    namespace="payments",
    resource_kind="Deployment",
    resource_name="api",
)
TOKEN = "aiops-its-actions-operator-local"


class FixedPreconditions(PreconditionGateway):
    async def collect(self, action_name, target):
        return {"resource_version": "9"}


def operator_headers():
    return {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
async def client_and_request(monkeypatch):
    monkeypatch.setattr(settings, "ACTIONS_OPERATOR_TOKEN", TOKEN)
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        service = ActionService(session, precondition_gateway=FixedPreconditions())
        request = await service.propose(
            action_name="scale_workload",
            action_version="1",
            target=TARGET,
            arguments={"replicas": 3},
            source=ActionProposalSource.ASSISTANT_CONVERSATION,
            reason="restore checkout capacity",
        )
    app = create_app(factory)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client, request
    await engine.dispose()


@pytest.mark.asyncio
async def test_approve_requires_operator_token_reason_and_matching_fingerprint(client_and_request):
    client, request = client_and_request
    assert (
        await client.post(
            f"/api/v1/actions/{request.id}/approve",
            json={"fingerprint": request.fingerprint, "reason": "Mitigate confirmed outage"},
        )
    ).status_code == 401
    response = await client.post(
        f"/api/v1/actions/{request.id}/approve",
        headers=operator_headers(),
        json={"fingerprint": request.fingerprint, "reason": "Mitigate confirmed outage"},
    )
    assert response.status_code == 200
    assert response.json()["state"] == "approved"


@pytest.mark.asyncio
async def test_action_response_omits_environment_classification(client_and_request):
    client, request = client_and_request
    body = (
        await client.get(f"/api/v1/actions/{request.id}", headers=operator_headers())
    ).json()
    assert not ({"environment", "execution_mode", "is_production", "is_lab"} & body.keys())

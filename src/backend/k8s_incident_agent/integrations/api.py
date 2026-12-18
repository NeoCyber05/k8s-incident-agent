"""Admin-only integration marketplace management routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Header, Query, Response, status
from typing import Any
from pymongo.asynchronous.database import AsyncDatabase
from fastapi import Request
from k8s_incident_agent.platform_kernel.mongo import get_mongo_database

def get_db(request: Request) -> AsyncDatabase:
    if get_mongo_database in request.app.dependency_overrides:
        return request.app.dependency_overrides[get_mongo_database]()
    if getattr(request.app.state, "mongo_db", None) is not None:
        return request.app.state.mongo_db
    return get_mongo_database()

get_db_session = get_db
AsyncSession = Any

from k8s_incident_agent.integrations.schemas import (
    BindingResponse,
    BindingUpdateRequest,
    CatalogEntryResponse,
    ConnectionCreateRequest,
    ConnectionResponse,
    ConnectionUpdateRequest,
    DisableOperationRequest,
    HealthResponse,
    InstallOperationRequest,
    OperationAcceptedResponse,
    OperationResponse,
    OperationType,
    TestConnectionRequest,
)
from k8s_incident_agent.integrations.service import IntegrationService
from k8s_incident_agent.platform_kernel.config import settings
from k8s_incident_agent.platform_kernel.errors import AuthenticationError
from k8s_incident_agent.platform_kernel.security import verify_bearer_token
from k8s_incident_agent.providers.contracts import ProviderCapability


async def authenticate_integrations_admin(authorization: str | None = Header(None)) -> None:
    if not authorization or not authorization.startswith("Bearer "):
        raise AuthenticationError("Missing or invalid Authorization header")
    token = authorization.split("Bearer ", 1)[1].strip()
    if not verify_bearer_token(token, settings.INTEGRATIONS_ADMIN_TOKEN):
        raise AuthenticationError("Invalid integrations admin token")


integrations_router = APIRouter(
    prefix="/api/v1/integrations",
    tags=["integrations"],
    dependencies=[Depends(authenticate_integrations_admin)],
)


@integrations_router.get("/catalog")
async def list_catalog(session: AsyncSession = Depends(get_db_session)) -> dict:
    items: list[CatalogEntryResponse] = await IntegrationService(session).list_catalog()
    return {"items": items, "total": len(items)}


@integrations_router.post(
    "/installations/{provider_id}/install",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=OperationAcceptedResponse,
)
async def install_provider(
    provider_id: str,
    body: InstallOperationRequest,
    session: AsyncSession = Depends(get_db_session),
) -> OperationAcceptedResponse:
    return await IntegrationService(session).enqueue_installation(
        provider_id,
        OperationType.INSTALL,
        version=body.version,
        idempotency_key=body.idempotency_key,
    )


@integrations_router.post(
    "/installations/{provider_id}/upgrade",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=OperationAcceptedResponse,
)
async def upgrade_provider(
    provider_id: str,
    body: InstallOperationRequest,
    session: AsyncSession = Depends(get_db_session),
) -> OperationAcceptedResponse:
    return await IntegrationService(session).enqueue_installation(
        provider_id,
        OperationType.UPGRADE,
        version=body.version,
        idempotency_key=body.idempotency_key,
    )


@integrations_router.post(
    "/installations/{provider_id}/rollback",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=OperationAcceptedResponse,
)
async def rollback_provider(
    provider_id: str,
    body: InstallOperationRequest,
    session: AsyncSession = Depends(get_db_session),
) -> OperationAcceptedResponse:
    return await IntegrationService(session).enqueue_installation(
        provider_id,
        OperationType.ROLLBACK,
        version=body.version,
        idempotency_key=body.idempotency_key,
    )


@integrations_router.post(
    "/installations/{provider_id}/disable",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=OperationAcceptedResponse,
)
async def disable_provider(
    provider_id: str,
    body: DisableOperationRequest,
    session: AsyncSession = Depends(get_db_session),
) -> OperationAcceptedResponse:
    return await IntegrationService(session).enqueue_installation(
        provider_id,
        OperationType.DISABLE,
        version=None,
        idempotency_key=body.idempotency_key,
    )


@integrations_router.get("/connections")
async def list_connections(session: AsyncSession = Depends(get_db_session)) -> dict:
    items = await IntegrationService(session).list_connections()
    return {"items": items, "total": len(items)}


@integrations_router.post(
    "/connections",
    status_code=status.HTTP_201_CREATED,
    response_model=ConnectionResponse,
)
async def create_connection(
    body: ConnectionCreateRequest,
    session: AsyncSession = Depends(get_db_session),
) -> ConnectionResponse:
    return await IntegrationService(session).create_connection(body)


@integrations_router.get("/connections/{connection_id}", response_model=ConnectionResponse)
async def get_connection(
    connection_id: str,
    session: AsyncSession = Depends(get_db_session),
) -> ConnectionResponse:
    return await IntegrationService(session).get_connection(connection_id)


@integrations_router.put("/connections/{connection_id}", response_model=ConnectionResponse)
async def update_connection(
    connection_id: str,
    body: ConnectionUpdateRequest,
    session: AsyncSession = Depends(get_db_session),
) -> ConnectionResponse:
    return await IntegrationService(session).update_connection(connection_id, body)


@integrations_router.delete("/connections/{connection_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_connection(
    connection_id: str,
    session: AsyncSession = Depends(get_db_session),
) -> Response:
    await IntegrationService(session).delete_connection(connection_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@integrations_router.post(
    "/connections/{connection_id}/test",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=OperationAcceptedResponse,
)
async def test_connection(
    connection_id: str,
    body: TestConnectionRequest,
    session: AsyncSession = Depends(get_db_session),
) -> OperationAcceptedResponse:
    return await IntegrationService(session).enqueue_connection_test(
        connection_id,
        body.idempotency_key,
    )


@integrations_router.get("/bindings")
async def list_bindings(session: AsyncSession = Depends(get_db_session)) -> dict:
    items = await IntegrationService(session).list_bindings()
    return {"items": items, "total": len(items)}


@integrations_router.get("/bindings/{capability}", response_model=BindingResponse)
async def get_binding(
    capability: ProviderCapability,
    session: AsyncSession = Depends(get_db_session),
) -> BindingResponse:
    return await IntegrationService(session).get_binding(capability)


@integrations_router.put("/bindings/{capability}", response_model=BindingResponse)
async def put_binding(
    capability: ProviderCapability,
    body: BindingUpdateRequest,
    session: AsyncSession = Depends(get_db_session),
) -> BindingResponse:
    return await IntegrationService(session).set_binding(capability, body.connection_id)


@integrations_router.get("/operations/{operation_id}", response_model=OperationResponse)
async def get_operation(
    operation_id: str,
    session: AsyncSession = Depends(get_db_session),
) -> OperationResponse:
    return await IntegrationService(session).get_operation(operation_id)


@integrations_router.get("/health", response_model=HealthResponse)
async def integration_health(session: AsyncSession = Depends(get_db_session)) -> HealthResponse:
    return await IntegrationService(session).health()


@integrations_router.get("/audit-events")
async def list_audit_events(
    limit: int = Query(100, ge=1, le=500),
    session: AsyncSession = Depends(get_db_session),
) -> dict:
    items, total = await IntegrationService(session).list_audit_events(limit)
    return {"items": items, "total": total}


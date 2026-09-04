from __future__ import annotations

from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from aiops_its.apps.api import create_app
from aiops_its.integrations.models import (
    ProviderAuditEventModel,
    ProviderBindingModel,
    ProviderCatalogEntryModel,
    ProviderConnectionModel,
    ProviderInstallationModel,
    ProviderOperationModel,
)
from aiops_its.platform_kernel.config import settings
from aiops_its.platform_kernel.database import Base


ADMIN_TOKEN = "integration-admin-test-token"
AUTH = {"Authorization": f"Bearer {ADMIN_TOKEN}"}


@pytest.fixture
async def integration_client(monkeypatch):
    monkeypatch.setattr(settings, "INTEGRATIONS_ADMIN_TOKEN", ADMIN_TOKEN)
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    with TestClient(create_app(factory)) as client:
        yield client, factory
    await engine.dispose()


async def _seed_provider(factory, provider_id: str = "prometheus", version: str = "1.0.0") -> None:
    now = datetime.now(timezone.utc)
    async with factory() as session:
        session.add(
            ProviderCatalogEntryModel(
                provider_id=provider_id,
                version=version,
                display_name=provider_id.title(),
                protocol_version="1.0",
                artifact_digest=f"sha256:{provider_id}-{version}",
                artifact_signature="ed25519:verified",
                dependency_lock={"python": "sha256:lock"},
                capabilities=["health.check", "metrics.query_range"],
                configuration_schema={"type": "object"},
                secret_fields=["bearer_token"],
                created_at=now,
                updated_at=now,
            )
        )
        await session.commit()


async def _mark_installed(factory, provider_id: str, version: str = "1.0.0") -> None:
    now = datetime.now(timezone.utc)
    async with factory() as session:
        installation = await session.get(ProviderInstallationModel, provider_id)
        if installation is None:
            installation = ProviderInstallationModel(
                provider_id=provider_id,
                installed_version=version,
                desired_version=version,
                previous_version=None,
                status="INSTALLED",
                enabled=True,
                created_at=now,
                updated_at=now,
            )
            session.add(installation)
        else:
            installation.installed_version = version
            installation.desired_version = version
            installation.status = "INSTALLED"
            installation.enabled = True
        await session.commit()


def test_all_integration_routes_require_the_admin_bearer_token(integration_client) -> None:
    client, _ = integration_client

    for path in ("/api/v1/integrations/catalog", "/api/v1/integrations/health"):
        missing = client.get(path)
        invalid = client.get(path, headers={"Authorization": "Bearer wrong"})
        assert missing.status_code == 401
        assert invalid.status_code == 401
        assert missing.json()["type"] == "https://errors.aiops.dev/unauthorized"


@pytest.mark.asyncio
async def test_catalog_and_install_enqueue_are_typed_and_idempotent(integration_client) -> None:
    client, factory = integration_client
    await _seed_provider(factory)

    catalog = client.get("/api/v1/integrations/catalog", headers=AUTH)
    first = client.post(
        "/api/v1/integrations/installations/prometheus/install",
        headers=AUTH,
        json={"version": "1.0.0", "idempotency_key": "install-prometheus-v1"},
    )
    replay = client.post(
        "/api/v1/integrations/installations/prometheus/install",
        headers=AUTH,
        json={"version": "1.0.0", "idempotency_key": "install-prometheus-v1"},
    )

    assert catalog.status_code == 200
    assert catalog.json()["items"][0]["provider_id"] == "prometheus"
    assert first.status_code == 202
    assert first.json() == replay.json()
    assert set(first.json()) == {"operation_id", "operation_type", "status"}
    async with factory() as session:
        operation_count = await session.scalar(select(func.count(ProviderOperationModel.id)))
        audit_count = await session.scalar(select(func.count(ProviderAuditEventModel.id)))
    assert operation_count == 1
    assert audit_count == 1


@pytest.mark.asyncio
async def test_idempotency_key_cannot_be_reused_for_a_different_target_version(
    integration_client,
) -> None:
    client, factory = integration_client
    await _seed_provider(factory, version="1.0.0")
    await _seed_provider(factory, version="2.0.0")

    first = client.post(
        "/api/v1/integrations/installations/prometheus/install",
        headers=AUTH,
        json={"version": "1.0.0", "idempotency_key": "install-prometheus"},
    )
    mismatched_replay = client.post(
        "/api/v1/integrations/installations/prometheus/install",
        headers=AUTH,
        json={"version": "2.0.0", "idempotency_key": "install-prometheus"},
    )

    assert first.status_code == 202
    assert mismatched_replay.status_code == 409
    async with factory() as session:
        operation_count = await session.scalar(select(func.count(ProviderOperationModel.id)))
    assert operation_count == 1


@pytest.mark.asyncio
async def test_upgrade_rollback_and_disable_mutations_return_queued_operations(
    integration_client,
) -> None:
    client, factory = integration_client
    await _seed_provider(factory, version="1.0.0")
    await _seed_provider(factory, version="2.0.0")
    await _mark_installed(factory, "prometheus", "1.0.0")
    async with factory() as session:
        installation = await session.get(ProviderInstallationModel, "prometheus")
        installation.previous_version = "1.0.0"
        await session.commit()

    requests = (
        ("upgrade", {"version": "2.0.0", "idempotency_key": "upgrade-1"}, "UPGRADE"),
        ("rollback", {"version": "1.0.0", "idempotency_key": "rollback-1"}, "ROLLBACK"),
        ("disable", {"idempotency_key": "disable-1"}, "DISABLE"),
    )
    for action, payload, operation_type in requests:
        response = client.post(
            f"/api/v1/integrations/installations/prometheus/{action}",
            headers=AUTH,
            json=payload,
        )
        assert response.status_code == 202
        assert response.json()["operation_type"] == operation_type
        assert response.json()["status"] == "QUEUED"


@pytest.mark.asyncio
async def test_connection_crud_and_test_never_serialize_secret_payloads(integration_client) -> None:
    client, factory = integration_client
    await _seed_provider(factory)
    await _mark_installed(factory, "prometheus")
    encrypted = {
        "algorithm": "AES-256-GCM",
        "key_version": "v2",
        "nonce_b64": "MDEyMzQ1Njc4OTAx",
        "ciphertext_b64": "YXV0aGVudGljYXRlZC1jaXBoZXJ0ZXh0",
    }

    created = client.post(
        "/api/v1/integrations/connections",
        headers=AUTH,
        json={
            "connection_id": "prometheus-prod",
            "provider_id": "prometheus",
            "display_name": "Production Prometheus",
            "parameters": {"url": "https://prometheus.internal"},
            "encrypted_secrets": {"bearer_token": encrypted},
        },
    )
    fetched = client.get("/api/v1/integrations/connections/prometheus-prod", headers=AUTH)
    listed = client.get("/api/v1/integrations/connections", headers=AUTH)
    tested = client.post(
        "/api/v1/integrations/connections/prometheus-prod/test",
        headers=AUTH,
        json={"idempotency_key": "test-prometheus-prod-1"},
    )

    assert created.status_code == 201
    assert fetched.status_code == 200
    assert listed.status_code == 200
    assert tested.status_code == 202
    for response in (created, fetched, listed, tested):
        serialized = response.text
        assert encrypted["nonce_b64"] not in serialized
        assert encrypted["ciphertext_b64"] not in serialized
        assert "plaintext" not in serialized
    assert created.json()["secrets"] == {
        "bearer_token": {
            "algorithm": "AES-256-GCM",
            "key_version": "v2",
            "ciphertext_bytes": 24,
        }
    }
    async with factory() as session:
        stored = await session.get(ProviderConnectionModel, "prometheus-prod")
    assert stored.parameters == {"url": "https://prometheus.internal"}
    assert stored.encrypted_secrets["bearer_token"]["ciphertext_b64"] == encrypted["ciphertext_b64"]
    assert stored.secret_metadata == created.json()["secrets"]


@pytest.mark.asyncio
async def test_put_binding_replaces_the_active_default_for_capability(integration_client) -> None:
    client, factory = integration_client
    for provider_id in ("prometheus", "victoriametrics"):
        await _seed_provider(factory, provider_id)
        await _mark_installed(factory, provider_id)
        response = client.post(
            "/api/v1/integrations/connections",
            headers=AUTH,
            json={
                "connection_id": f"{provider_id}-prod",
                "provider_id": provider_id,
                "display_name": provider_id.title(),
                "parameters": {"url": f"https://{provider_id}.internal"},
            },
        )
        assert response.status_code == 201

    first = client.put(
        "/api/v1/integrations/bindings/metrics.query_range",
        headers=AUTH,
        json={"connection_id": "prometheus-prod"},
    )
    second = client.put(
        "/api/v1/integrations/bindings/metrics.query_range",
        headers=AUTH,
        json={"connection_id": "victoriametrics-prod"},
    )
    fetched = client.get(
        "/api/v1/integrations/bindings/metrics.query_range",
        headers=AUTH,
    )

    assert first.status_code == 200
    assert second.status_code == 200
    assert fetched.json()["connection_id"] == "victoriametrics-prod"
    async with factory() as session:
        active_count = await session.scalar(
            select(func.count(ProviderBindingModel.id)).where(ProviderBindingModel.active.is_(True))
        )
    assert active_count == 1


@pytest.mark.asyncio
async def test_operation_health_audit_and_connection_update_delete_shapes(integration_client) -> None:
    client, factory = integration_client
    await _seed_provider(factory)
    await _mark_installed(factory, "prometheus")
    created = client.post(
        "/api/v1/integrations/connections",
        headers=AUTH,
        json={
            "connection_id": "prometheus-prod",
            "provider_id": "prometheus",
            "display_name": "Production Prometheus",
            "parameters": {"url": "https://prometheus.internal"},
        },
    )
    updated = client.put(
        "/api/v1/integrations/connections/prometheus-prod",
        headers=AUTH,
        json={"display_name": "Primary Prometheus", "parameters": {"url": "https://prometheus-2.internal"}},
    )
    queued = client.post(
        "/api/v1/integrations/connections/prometheus-prod/test",
        headers=AUTH,
        json={"idempotency_key": "connection-health-1"},
    )
    operation = client.get(
        f"/api/v1/integrations/operations/{queued.json()['operation_id']}",
        headers=AUTH,
    )
    health = client.get("/api/v1/integrations/health", headers=AUTH)
    audit = client.get("/api/v1/integrations/audit-events", headers=AUTH)
    deleted = client.delete("/api/v1/integrations/connections/prometheus-prod", headers=AUTH)

    assert created.status_code == 201
    assert updated.status_code == 200
    assert updated.json()["display_name"] == "Primary Prometheus"
    assert operation.status_code == 200
    assert operation.json()["status"] == "QUEUED"
    assert health.status_code == 200
    assert set(health.json()) == {"status", "queued_operations", "installed_providers", "enabled_connections"}
    assert audit.status_code == 200
    assert audit.json()["total"] >= 3
    assert deleted.status_code == 204
    async with factory() as session:
        assert await session.get(ProviderConnectionModel, "prometheus-prod") is None

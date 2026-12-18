from __future__ import annotations

from dataclasses import fields
from datetime import datetime, timezone

import httpx
import pytest

from k8s_incident_agent.apps.api import create_app
from k8s_incident_agent.integrations.documents import (
    binding_to_document,
    catalog_to_document,
    connection_from_document,
    connection_to_document,
    installation_from_document,
    installation_to_document,
    operation_to_document,
)
from k8s_incident_agent.integrations.models import (
    ProviderBindingModel,
    ProviderCatalogEntryModel,
    ProviderConnectionModel,
    ProviderInstallationModel,
    ProviderOperationModel,
)
from k8s_incident_agent.platform_kernel.config import settings

ADMIN_TOKEN = "integration-admin-test-token"
AUTH = {"Authorization": f"Bearer {ADMIN_TOKEN}"}

# Collection name and *_to_document mapper for each model this test seeds directly.
_COLLECTIONS = {
    ProviderCatalogEntryModel: ("provider_catalog_entries", catalog_to_document),
    ProviderInstallationModel: ("provider_installations", installation_to_document),
    ProviderConnectionModel: ("provider_connections", connection_to_document),
    ProviderBindingModel: ("provider_bindings", binding_to_document),
    ProviderOperationModel: ("provider_operations", operation_to_document),
}


async def _seed(db, model) -> None:
    """Persist a pure-dataclass integrations model the same way the application would."""
    _, to_document = _COLLECTIONS[type(model)]
    doc = to_document(**{f.name: getattr(model, f.name) for f in fields(model)})
    collection, _ = _COLLECTIONS[type(model)]
    await db[collection].replace_one({"_id": doc["_id"]}, doc, upsert=True)


@pytest.fixture
async def integration_client(mongo_db, monkeypatch):
    monkeypatch.setattr(settings, "INTEGRATIONS_ADMIN_TOKEN", ADMIN_TOKEN)
    app = create_app(db=mongo_db)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        yield client, mongo_db


async def _seed_provider(db, provider_id: str = "prometheus", version: str = "1.0.0") -> None:
    now = datetime.now(timezone.utc)
    await _seed(
        db,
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
        ),
    )


async def _mark_installed(db, provider_id: str, version: str = "1.0.0") -> None:
    doc = await db.provider_installations.find_one({"_id": provider_id})
    now = datetime.now(timezone.utc)
    if doc is None:
        await _seed(
            db,
            ProviderInstallationModel(
                provider_id=provider_id,
                installed_version=version,
                desired_version=version,
                previous_version=None,
                status="INSTALLED",
                enabled=True,
                created_at=now,
                updated_at=now,
            ),
        )
    else:
        installation = installation_from_document(doc)
        await _seed(
            db,
            ProviderInstallationModel(
                provider_id=provider_id,
                installed_version=version,
                desired_version=version,
                previous_version=installation.previous_version,
                status="INSTALLED",
                enabled=True,
                created_at=installation.created_at,
                updated_at=now,
            ),
        )


async def test_all_integration_routes_require_the_admin_bearer_token(integration_client) -> None:
    client, _ = integration_client

    for path in ("/api/v1/integrations/catalog", "/api/v1/integrations/health"):
        missing = await client.get(path)
        invalid = await client.get(path, headers={"Authorization": "Bearer wrong"})
        assert missing.status_code == 401
        assert invalid.status_code == 401
        assert missing.json()["type"] == "https://errors.aiops.dev/unauthorized"


async def test_catalog_and_install_enqueue_are_typed_and_idempotent(integration_client) -> None:
    client, db = integration_client
    await _seed_provider(db)

    catalog = await client.get("/api/v1/integrations/catalog", headers=AUTH)
    first = await client.post(
        "/api/v1/integrations/installations/prometheus/install",
        headers=AUTH,
        json={"version": "1.0.0", "idempotency_key": "install-prometheus-v1"},
    )
    replay = await client.post(
        "/api/v1/integrations/installations/prometheus/install",
        headers=AUTH,
        json={"version": "1.0.0", "idempotency_key": "install-prometheus-v1"},
    )

    assert catalog.status_code == 200
    assert catalog.json()["items"][0]["provider_id"] == "prometheus"
    assert first.status_code == 202
    assert first.json() == replay.json()
    assert set(first.json()) == {"operation_id", "operation_type", "status"}
    assert await db.provider_operations.count_documents({}) == 1
    assert await db.provider_audit_events.count_documents({}) == 1


async def test_idempotency_key_cannot_be_reused_for_a_different_target_version(
    integration_client,
) -> None:
    client, db = integration_client
    await _seed_provider(db, version="1.0.0")
    await _seed_provider(db, version="2.0.0")

    first = await client.post(
        "/api/v1/integrations/installations/prometheus/install",
        headers=AUTH,
        json={"version": "1.0.0", "idempotency_key": "install-prometheus"},
    )
    mismatched_replay = await client.post(
        "/api/v1/integrations/installations/prometheus/install",
        headers=AUTH,
        json={"version": "2.0.0", "idempotency_key": "install-prometheus"},
    )

    assert first.status_code == 202
    assert mismatched_replay.status_code == 409
    assert await db.provider_operations.count_documents({}) == 1


async def test_upgrade_rollback_and_disable_mutations_return_queued_operations(
    integration_client,
) -> None:
    client, db = integration_client
    await _seed_provider(db, version="1.0.0")
    await _seed_provider(db, version="2.0.0")
    await _mark_installed(db, "prometheus", "1.0.0")
    doc = await db.provider_installations.find_one({"_id": "prometheus"})
    installation = installation_from_document(doc)
    await _seed(
        db,
        ProviderInstallationModel(
            provider_id="prometheus",
            installed_version=installation.installed_version,
            desired_version=installation.desired_version,
            previous_version="1.0.0",
            status=installation.status,
            enabled=installation.enabled,
            created_at=installation.created_at,
            updated_at=installation.updated_at,
        ),
    )

    requests = (
        ("upgrade", {"version": "2.0.0", "idempotency_key": "upgrade-1"}, "UPGRADE"),
        ("rollback", {"version": "1.0.0", "idempotency_key": "rollback-1"}, "ROLLBACK"),
        ("disable", {"idempotency_key": "disable-1"}, "DISABLE"),
    )
    for action, payload, operation_type in requests:
        response = await client.post(
            f"/api/v1/integrations/installations/prometheus/{action}",
            headers=AUTH,
            json=payload,
        )
        assert response.status_code == 202
        assert response.json()["operation_type"] == operation_type
        assert response.json()["status"] == "QUEUED"


async def test_connection_crud_and_test_never_serialize_secret_payloads(integration_client) -> None:
    client, db = integration_client
    await _seed_provider(db)
    await _mark_installed(db, "prometheus")
    encrypted = {
        "algorithm": "AES-256-GCM",
        "key_version": "v2",
        "nonce_b64": "MDEyMzQ1Njc4OTAx",
        "ciphertext_b64": "YXV0aGVudGljYXRlZC1jaXBoZXJ0ZXh0",
    }

    created = await client.post(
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
    fetched = await client.get("/api/v1/integrations/connections/prometheus-prod", headers=AUTH)
    listed = await client.get("/api/v1/integrations/connections", headers=AUTH)
    tested = await client.post(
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
    doc = await db.provider_connections.find_one({"_id": "prometheus-prod"})
    stored = connection_from_document(doc)
    assert stored.parameters == {"url": "https://prometheus.internal"}
    assert stored.encrypted_secrets["bearer_token"]["ciphertext_b64"] == encrypted["ciphertext_b64"]
    assert stored.secret_metadata == created.json()["secrets"]


async def test_put_binding_replaces_the_active_default_for_capability(integration_client) -> None:
    client, db = integration_client
    for provider_id in ("prometheus", "victoriametrics"):
        await _seed_provider(db, provider_id)
        await _mark_installed(db, provider_id)
        response = await client.post(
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

    first = await client.put(
        "/api/v1/integrations/bindings/metrics.query_range",
        headers=AUTH,
        json={"connection_id": "prometheus-prod"},
    )
    second = await client.put(
        "/api/v1/integrations/bindings/metrics.query_range",
        headers=AUTH,
        json={"connection_id": "victoriametrics-prod"},
    )
    fetched = await client.get(
        "/api/v1/integrations/bindings/metrics.query_range",
        headers=AUTH,
    )

    assert first.status_code == 200
    assert second.status_code == 200
    assert fetched.json()["connection_id"] == "victoriametrics-prod"
    assert await db.provider_bindings.count_documents({"active": True}) == 1


async def test_operation_health_audit_and_connection_update_delete_shapes(integration_client) -> None:
    client, db = integration_client
    await _seed_provider(db)
    await _mark_installed(db, "prometheus")
    created = await client.post(
        "/api/v1/integrations/connections",
        headers=AUTH,
        json={
            "connection_id": "prometheus-prod",
            "provider_id": "prometheus",
            "display_name": "Production Prometheus",
            "parameters": {"url": "https://prometheus.internal"},
        },
    )
    updated = await client.put(
        "/api/v1/integrations/connections/prometheus-prod",
        headers=AUTH,
        json={"display_name": "Primary Prometheus", "parameters": {"url": "https://prometheus-2.internal"}},
    )
    queued = await client.post(
        "/api/v1/integrations/connections/prometheus-prod/test",
        headers=AUTH,
        json={"idempotency_key": "connection-health-1"},
    )
    operation = await client.get(
        f"/api/v1/integrations/operations/{queued.json()['operation_id']}",
        headers=AUTH,
    )
    health = await client.get("/api/v1/integrations/health", headers=AUTH)
    audit = await client.get("/api/v1/integrations/audit-events", headers=AUTH)
    deleted = await client.delete("/api/v1/integrations/connections/prometheus-prod", headers=AUTH)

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
    assert await db.provider_connections.find_one({"_id": "prometheus-prod"}) is None

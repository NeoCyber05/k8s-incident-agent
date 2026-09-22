from datetime import datetime, timezone

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from aiops_its.integrations.models import ProviderOperationModel
from aiops_its.integrations.repository import CatalogRepository
from aiops_its.platform_kernel.database import Base
from aiops_its.providers import ProviderCapability, ProviderManifest


@pytest.fixture
async def integration_session():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        yield session
    await engine.dispose()


@pytest.mark.asyncio
async def test_catalog_repository_stores_an_already_verified_manifest(integration_session) -> None:
    manifest = ProviderManifest(
        provider_id="prometheus",
        display_name="Prometheus",
        version="1.0.0",
        protocol_version="1.0",
        artifact_digest="sha256:artifact",
        artifact_signature="ed25519:verified-upstream",
        dependency_lock={"python": "sha256:lock"},
        capabilities=frozenset(
            {ProviderCapability.HEALTH_CHECK, ProviderCapability.METRICS_QUERY_RANGE}
        ),
        configuration_schema={"type": "object"},
        secret_fields=frozenset({"bearer_token"}),
    )

    repository = CatalogRepository(integration_session)
    await repository.store_verified_manifest(manifest)
    await integration_session.commit()

    stored = await repository.get("prometheus", "1.0.0")
    assert stored.artifact_signature == "ed25519:verified-upstream"
    assert stored.capabilities == ["health.check", "metrics.query_range"]


@pytest.mark.asyncio
async def test_operation_idempotency_has_a_database_unique_constraint(integration_session) -> None:
    now = datetime.now(timezone.utc)
    common = {
        "operation_type": "INSTALL",
        "resource_key": "provider:prometheus",
        "provider_id": "prometheus",
        "connection_id": None,
        "target_version": "1.0.0",
        "idempotency_key": "install-once",
        "status": "QUEUED",
        "request_payload": {"target_version": "1.0.0"},
        "result_metadata": {},
        "created_at": now,
        "updated_at": now,
    }
    integration_session.add_all(
        [
            ProviderOperationModel(id="operation-1", **common),
            ProviderOperationModel(id="operation-2", **common),
        ]
    )

    with pytest.raises(IntegrityError):
        await integration_session.commit()


from datetime import datetime, timezone

from pymongo.errors import DuplicateKeyError
import pytest
from tests.mongo_seed import flush

from k8s_incident_agent import mongo_collections
from k8s_incident_agent.integrations.documents import operation_to_document
from k8s_incident_agent.integrations.repository import CatalogRepository
from k8s_incident_agent.integrations.schema import PROVIDER_OPERATIONS_COLLECTION
from k8s_incident_agent.providers import ProviderCapability, ProviderManifest


@pytest.fixture
async def integration_session(mongo_session_factory):
    factory = mongo_session_factory
    async with factory() as session:
        yield session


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
    await flush(integration_session)

    stored = await repository.get("prometheus", "1.0.0")
    assert stored.artifact_signature == "ed25519:verified-upstream"
    assert stored.capabilities == ["health.check", "metrics.query_range"]


@pytest.mark.asyncio
async def test_operation_idempotency_has_a_database_unique_constraint(integration_session) -> None:
    await mongo_collections.bootstrap(integration_session)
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
    await integration_session[PROVIDER_OPERATIONS_COLLECTION].insert_one(operation_to_document(id="operation-1", **common))
    with pytest.raises(DuplicateKeyError):
        await integration_session[PROVIDER_OPERATIONS_COLLECTION].insert_one(operation_to_document(id="operation-2", **common))


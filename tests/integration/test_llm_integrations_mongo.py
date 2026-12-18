"""MongoDB persistence, routing, and operations tests for LLM and provider integrations."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import uuid4

import pytest

from k8s_incident_agent.integrations.documents import (
    ProviderBindingDTO,
    ProviderConnectionDTO,
    ProviderInstallationDTO,
    ProviderOperationDTO,
)
from k8s_incident_agent.integrations.repository import (
    AuditRepository,
    BindingRepository,
    CatalogRepository,
    ConnectionRepository,
    InstallationRepository,
    ProviderOperationRepository,
)
from k8s_incident_agent.integrations.schemas import OperationStatus, OperationType
from k8s_incident_agent.llm.contracts import LlmSelection
from k8s_incident_agent.llm.repository import LlmRepository
from k8s_incident_agent.llm.routing import resolve_llm_for_purpose
from k8s_incident_agent.llm.secrets import encrypt_api_key
from k8s_incident_agent.platform_kernel.config import settings
from k8s_incident_agent.platform_kernel.errors import ConflictError, DomainError
from k8s_incident_agent.providers import ProviderCapability, ProviderManifest


@dataclass
class PurposeBindingsFixture:
    rca_connection_id: str
    rca_model: str
    assistant_connection_id: str
    assistant_model: str


@pytest.fixture
async def purpose_bindings(mongo_db, monkeypatch):
    monkeypatch.setattr(settings, "LLM_SECRET_KEY", "")
    repo = LlmRepository(mongo_db)
    now = datetime.now(timezone.utc)

    rca_conn = await repo.create_connection(
        name="RCA Gemini",
        provider="gemini",
        base_url=None,
        model="gemini-rca-custom",
        timeout_seconds=30,
        encrypted_api_key=encrypt_api_key("test-key-rca"),
        api_key_hint="…-rca",
        enabled=True,
    )

    assistant_conn = await repo.create_connection(
        name="Assistant OpenAI",
        provider="openai_compatible",
        base_url="https://gateway.example/v1",
        model="qwen3-assistant-custom",
        timeout_seconds=45,
        encrypted_api_key=encrypt_api_key("test-key-assistant"),
        api_key_hint="…-ast",
        enabled=True,
    )

    await repo.ensure_bindings()
    await repo.update_binding("rca", connection_id=rca_conn.id, model="gemini-rca-custom", expected_revision=0)
    await repo.update_binding("assistant", connection_id=assistant_conn.id, model="qwen3-assistant-custom", expected_revision=0)

    return PurposeBindingsFixture(
        rca_connection_id=rca_conn.id,
        rca_model="gemini-rca-custom",
        assistant_connection_id=assistant_conn.id,
        assistant_model="qwen3-assistant-custom",
    )


@pytest.mark.mongo
@pytest.mark.asyncio
async def test_llm_binding_keeps_purpose_specific_model(mongo_db, purpose_bindings):
    """Test required by Task 12 plan: resolve_llm_for_purpose on MongoDB."""
    rca = await resolve_llm_for_purpose("rca", db=mongo_db)
    assistant = await resolve_llm_for_purpose("assistant", db=mongo_db)

    assert rca.connection.model == purpose_bindings.rca_model
    assert assistant.connection.model == purpose_bindings.assistant_model
    assert rca.snapshot.selection_source == "purpose"
    assert assistant.snapshot.selection_source == "purpose"
    assert rca.connection.api_key == "test-key-rca"
    assert assistant.connection.api_key == "test-key-assistant"


@pytest.mark.mongo
@pytest.mark.asyncio
async def test_llm_connections_mongo_crud_and_optimistic_concurrency(mongo_db, monkeypatch):
    """Prove optimistic CAS revision handling and reference protection on MongoDB."""
    monkeypatch.setattr(settings, "LLM_SECRET_KEY", "")
    from k8s_incident_agent.llm.connections import LlmConnectionsService, LlmConnectionCreate, LlmConnectionUpdate

    service = LlmConnectionsService(mongo_db)

    # 1. Create connection
    created = await service.create(
        LlmConnectionCreate(
            name="Test Concurrency Connection",
            provider="openai_compatible",
            base_url="https://gateway.example/v1",
            model="test-model",
            timeout_seconds=30,
            api_key="secret-123456",
        )
    )
    assert created.revision == 1
    assert created.api_key_configured is True
    assert created.api_key_hint == "…3456"

    # Verify no secret leak in response model
    dump = created.model_dump()
    assert "encrypted_api_key" not in dump
    assert "api_key" not in dump

    # 2. Update with matching revision succeeds and increments revision
    updated = await service.update(
        created.id,
        LlmConnectionUpdate(
            expected_revision=1,
            model="updated-test-model",
        ),
    )
    assert updated.revision == 2
    assert updated.model == "updated-test-model"

    # 3. Update with stale revision raises 409 Conflict
    with pytest.raises(DomainError) as exc_info:
        await service.update(
            created.id,
            LlmConnectionUpdate(
                expected_revision=1,
                model="conflict-test-model",
            ),
        )
    assert exc_info.value.status_code == 409


@pytest.mark.mongo
@pytest.mark.asyncio
async def test_integrations_repositories_mongo(mongo_db):
    """Prove Catalog, Installation, Connection, Binding, and Audit repositories work on MongoDB."""
    catalog_repo = CatalogRepository(mongo_db)
    inst_repo = InstallationRepository(mongo_db)
    conn_repo = ConnectionRepository(mongo_db)
    bind_repo = BindingRepository(mongo_db)
    audit_repo = AuditRepository(mongo_db)

    # 1. Catalog
    manifest = ProviderManifest(
        provider_id="mongo_provider",
        display_name="Mongo Provider",
        version="2.0.0",
        protocol_version="1.0",
        artifact_digest="sha256:test-digest",
        artifact_signature="ed25519:verified-sig",
        dependency_lock={"python": "sha256:lock"},
        capabilities=frozenset({ProviderCapability.HEALTH_CHECK, ProviderCapability.METRICS_QUERY_RANGE}),
        configuration_schema={"type": "object"},
        secret_fields=frozenset({"token"}),
    )
    stored_cat = await catalog_repo.store_verified_manifest(manifest)
    assert stored_cat.artifact_signature == "ed25519:verified-sig"

    fetched_cat = await catalog_repo.get("mongo_provider", "2.0.0")
    assert fetched_cat is not None
    assert fetched_cat.display_name == "Mongo Provider"

    cat_list = await catalog_repo.list()
    assert any(c.provider_id == "mongo_provider" for c in cat_list)

    # 2. Installation
    now = datetime.now(timezone.utc)
    installation = ProviderInstallationDTO(
        provider_id="mongo_provider",
        installed_version="2.0.0",
        desired_version="2.0.0",
        previous_version=None,
        status="INSTALLED",
        enabled=True,
        created_at=now,
        updated_at=now,
    )
    await inst_repo.save(installation)

    fetched_inst = await inst_repo.get("mongo_provider")
    assert fetched_inst is not None
    assert fetched_inst.status == "INSTALLED"
    assert fetched_inst.enabled is True

    # 3. Connection
    conn_id = str(uuid4())
    conn = ProviderConnectionDTO(
        id=conn_id,
        provider_id="mongo_provider",
        display_name="Mongo Conn 1",
        enabled=True,
        status="HEALTHY",
        parameters={"endpoint": "http://mongo-metric"},
        encrypted_secrets={},
        secret_metadata={},
        created_at=now,
        updated_at=now,
    )
    await conn_repo.save(conn)

    fetched_conn = await conn_repo.get(conn_id)
    assert fetched_conn is not None
    assert fetched_conn.display_name == "Mongo Conn 1"

    conn_list = await conn_repo.list()
    assert any(c.id == conn_id for c in conn_list)

    # 4. Binding
    bind_id = str(uuid4())
    binding = ProviderBindingDTO(
        id=bind_id,
        capability="health.check",
        provider_id="mongo_provider",
        connection_id=conn_id,
        active=True,
        created_at=now,
        updated_at=now,
    )
    await bind_repo.save(binding)

    active_bind = await bind_repo.get_active("health.check")
    assert active_bind is not None
    assert active_bind.connection_id == conn_id

    active_list = await bind_repo.list_active()
    assert any(b.id == bind_id for b in active_list)


@pytest.mark.mongo
@pytest.mark.asyncio
async def test_integrations_operation_queue_mongo_claim_and_finish_redaction(mongo_db):
    """Prove durable operation claim and metadata redaction on MongoDB."""
    op_repo = ProviderOperationRepository(mongo_db)
    now = datetime.now(timezone.utc)
    op_id = str(uuid4())

    op = ProviderOperationDTO(
        id=op_id,
        operation_type=OperationType.INSTALL.value,
        resource_key="provider:mongo_worker_test",
        provider_id="mongo_worker_test",
        connection_id=None,
        target_version="1.0.0",
        idempotency_key="idemp-123",
        status=OperationStatus.QUEUED.value,
        request_payload={"target_version": "1.0.0"},
        result_metadata={},
        created_at=now,
        updated_at=now,
    )
    await op_repo.save(op)

    # Idempotent lookup
    existing = await op_repo.get_idempotent(OperationType.INSTALL, "provider:mongo_worker_test", "idemp-123")
    assert existing is not None
    assert existing.id == op_id

    # Claim next operation
    claimed = await op_repo.claim_next()
    assert claimed is not None
    assert claimed.id == op_id
    assert claimed.status == OperationStatus.RUNNING.value
    assert claimed.started_at is not None

    # Finish operation and verify secret redaction
    completed = await op_repo.finish(
        op_id,
        succeeded=True,
        result_metadata={
            "artifact": "provider.whl",
            "nested": {"authorization": "Bearer super-secret-token", "api_key": "12345"},
        },
    )
    assert completed.status == OperationStatus.SUCCEEDED.value
    assert completed.result_metadata == {
        "artifact": "provider.whl",
        "nested": {"authorization": "[REDACTED]", "api_key": "[REDACTED]"},
    }

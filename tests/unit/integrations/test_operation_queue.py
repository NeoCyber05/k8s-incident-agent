from datetime import datetime, timezone

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from aiops_its.integrations.models import ProviderOperationModel
from aiops_its.integrations.repository import ProviderOperationRepository
from aiops_its.platform_kernel.database import Base


@pytest.mark.asyncio
async def test_operation_queue_claims_work_and_persists_only_redacted_result_metadata() -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    now = datetime.now(timezone.utc)

    async with factory() as session:
        session.add(
            ProviderOperationModel(
                id="operation-1",
                operation_type="INSTALL",
                resource_key="provider:prometheus",
                provider_id="prometheus",
                connection_id=None,
                target_version="1.0.0",
                idempotency_key="install-1",
                status="QUEUED",
                request_payload={"target_version": "1.0.0"},
                result_metadata={},
                created_at=now,
                updated_at=now,
            )
        )
        await session.commit()
        repository = ProviderOperationRepository(session)

        claimed = await repository.claim_next()
        assert claimed is not None
        assert claimed.status == "RUNNING"
        completed = await repository.finish(
            claimed.id,
            succeeded=True,
            result_metadata={
                "artifact": "provider.whl",
                "nested": {"authorization": "Bearer must-not-persist"},
            },
        )

        assert claimed.status == "SUCCEEDED"
        assert completed.result_metadata == {
            "artifact": "provider.whl",
            "nested": {"authorization": "[REDACTED]"},
        }

    await engine.dispose()

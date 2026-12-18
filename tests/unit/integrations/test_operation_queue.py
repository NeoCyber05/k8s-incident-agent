from datetime import datetime, timezone

import pytest
from tests.mongo_seed import seed, flush
from k8s_incident_agent.platform_kernel.mongo import commit_unit

from k8s_incident_agent.integrations.models import ProviderOperationModel
from k8s_incident_agent.integrations.repository import ProviderOperationRepository


@pytest.mark.asyncio
async def test_operation_queue_claims_work_and_persists_only_redacted_result_metadata(mongo_session_factory) -> None:
    factory = mongo_session_factory
    now = datetime.now(timezone.utc)

    async with factory() as session:
        await seed(session, 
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
        await flush(session)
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


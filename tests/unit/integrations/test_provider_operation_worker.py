from __future__ import annotations

import pytest

from k8s_incident_agent.providers.contracts import ProviderError, ProviderErrorCode
from k8s_incident_agent.integrations.worker import ProviderOperationWorker


class FakeOperation:
    id = "op-1"
    operation_type = "INSTALL"
    resource_key = "prometheus"
    request_metadata = {"provider_id": "prometheus", "version": "1.0.0"}


class FakeRepository:
    def __init__(self, operation=FakeOperation()):
        self.operation = operation
        self.finished = []

    async def claim_next(self):
        operation, self.operation = self.operation, None
        return operation

    async def finish(self, operation_id, **kwargs):
        self.finished.append((operation_id, kwargs))
        return self.operation


@pytest.mark.asyncio
async def test_worker_finishes_successful_operation_with_redacted_metadata():
    repository = FakeRepository()

    async def execute(operation):
        return {"status": "installed", "token": "must-not-leak"}

    assert await ProviderOperationWorker(repository, execute).run_once() is True
    assert repository.finished[0][0] == "op-1"
    assert repository.finished[0][1]["succeeded"] is True
    assert repository.finished[0][1]["result_metadata"]["token"] == "[REDACTED]"


@pytest.mark.asyncio
async def test_worker_maps_provider_error_and_keeps_polling():
    repository = FakeRepository()

    async def execute(operation):
        raise ProviderError(
            provider_id="prometheus",
            code=ProviderErrorCode.TIMEOUT,
            message="deadline",
            retryable=True,
            metadata={"token": "hidden"},
        )

    assert await ProviderOperationWorker(repository, execute).run_once() is True
    _, result = repository.finished[0]
    assert result["succeeded"] is False
    assert result["error_code"] == "timeout"
    assert result["error_message"] == "deadline"


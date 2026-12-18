"""Durable provider-operation execution boundary."""

from __future__ import annotations

import inspect
from collections.abc import Awaitable, Callable
from typing import Any

from k8s_incident_agent.providers.contracts import ProviderError, redact_provider_metadata


class ProviderOperationWorker:
    """Claim one PostgreSQL-backed operation and always persist its outcome."""

    def __init__(self, repository: Any, executor: Callable[[Any], Any]) -> None:
        self.repository = repository
        self.executor = executor

    async def run_once(self) -> bool:
        operation = await self.repository.claim_next()
        if operation is None:
            return False
        try:
            result = self.executor(operation)
            if inspect.isawaitable(result):
                result = await result
            metadata = redact_provider_metadata(result if isinstance(result, dict) else {"result": result})
        except ProviderError as error:
            await self.repository.finish(
                operation.id,
                succeeded=False,
                error_code=error.code.value,
                error_message=str(error),
                result_metadata=redact_provider_metadata(error.redacted_metadata),
            )
            return True
        except Exception as error:  # keep the worker alive for the next operation
            await self.repository.finish(
                operation.id,
                succeeded=False,
                error_code="internal",
                error_message="provider operation failed",
                result_metadata={"error": str(error)[:512]},
            )
            return True
        await self.repository.finish(
            operation.id,
            succeeded=True,
            result_metadata=metadata,
        )
        return True


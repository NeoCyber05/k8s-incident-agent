from datetime import datetime, timedelta, timezone

import pytest

from k8s_incident_agent.providers.contracts import (
    InvocationContext,
    ProviderCapability,
    ProviderError,
    ProviderErrorCode,
    ProviderResult,
)
from k8s_incident_agent.providers.gateway import ProviderGateway


class FakeRunner:
    def __init__(self):
        self.calls = []

    async def invoke(self, provider_id, capability, operation, input, context):
        self.calls.append((provider_id, capability, operation, input, context))
        return ProviderResult(
            provider_id=provider_id,
            value={"result": "ok"},
            latency_ms=2,
            metadata={"connection_id": "conn-1"},
        )


@pytest.mark.asyncio
async def test_gateway_resolves_binding_and_invokes_runner_with_typed_context():
    runner = FakeRunner()

    async def resolve(capability):
        return {"provider_id": "prometheus", "connection_id": "conn-1"}

    gateway = ProviderGateway(runner=runner, binding_resolver=resolve)
    context = InvocationContext(
        invocation_id="inv-1",
        correlation_id="corr-1",
        deadline_at=datetime.now(timezone.utc) + timedelta(seconds=5),
    )

    result = await gateway.invoke(
        ProviderCapability.METRICS_QUERY_RANGE,
        "query_range",
        {"query": "up", "start": 1},
        context,
    )

    assert result.value == {"result": "ok"}
    assert runner.calls[0][0:3] == ("prometheus", "metrics.query_range", "query_range")
    assert runner.calls[0][3] == {"query": "up", "start": 1}


@pytest.mark.asyncio
async def test_gateway_maps_missing_binding_to_not_installed():
    async def resolve(capability):
        return None

    gateway = ProviderGateway(runner=FakeRunner(), binding_resolver=resolve)
    context = InvocationContext(
        invocation_id="inv-2",
        correlation_id="corr-2",
        deadline_at=datetime.now(timezone.utc) + timedelta(seconds=5),
    )

    with pytest.raises(ProviderError) as error:
        await gateway.invoke(
            ProviderCapability.LOGS_QUERY_RANGE,
            "query_range",
            {},
            context,
        )

    assert error.value.code == ProviderErrorCode.NOT_INSTALLED
    assert error.value.retryable is False


@pytest.mark.asyncio
async def test_gateway_preserves_provider_error_taxonomy():
    class FailingRunner:
        async def invoke(self, *args, **kwargs):
            raise ProviderError(
                provider_id="loki",
                code=ProviderErrorCode.RATE_LIMITED,
                message="rate limited",
                retryable=True,
            )

    async def resolve(capability):
        return {"provider_id": "loki", "connection_id": "conn-2"}

    gateway = ProviderGateway(runner=FailingRunner(), binding_resolver=resolve)
    context = InvocationContext(
        invocation_id="inv-3",
        correlation_id="corr-3",
        deadline_at=datetime.now(timezone.utc) + timedelta(seconds=5),
    )
    with pytest.raises(ProviderError) as error:
        await gateway.invoke(ProviderCapability.LOGS_QUERY_RANGE, "query_range", {}, context)

    assert error.value.code == ProviderErrorCode.RATE_LIMITED
    assert error.value.retryable is True

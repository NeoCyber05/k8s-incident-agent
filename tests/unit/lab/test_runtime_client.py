import httpx
import pytest

from aiops_its.lab.runtime_client import AIOpsLabRuntimeClient, AIOpsLabRuntimeError


@pytest.mark.asyncio
async def test_runtime_client_classifies_an_unreachable_runtime() -> None:
    def unavailable(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    client = AIOpsLabRuntimeClient(
        "http://runtime.test",
        transport=httpx.MockTransport(unavailable),
    )

    with pytest.raises(AIOpsLabRuntimeError) as error:
        await client.start("hotel-problem")

    assert error.value.code == "RUNTIME_UNREACHABLE"


@pytest.mark.asyncio
async def test_runtime_client_classifies_authorization_failures_without_exposing_body() -> None:
    def unauthorized(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"detail": "secret upstream response"})

    client = AIOpsLabRuntimeClient(
        "http://runtime.test",
        transport=httpx.MockTransport(unauthorized),
    )

    with pytest.raises(AIOpsLabRuntimeError) as error:
        await client.start("hotel-problem")

    assert error.value.code == "RUNTIME_AUTH_FAILED"
    assert "secret upstream response" not in str(error.value)


@pytest.mark.asyncio
async def test_runtime_readiness_returns_the_runtime_and_kubernetes_preflight() -> None:
    def ready(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/runtime/readiness"
        return httpx.Response(
            200,
            json={"ready": True, "runtime": True, "kubernetes": True, "code": None},
        )

    client = AIOpsLabRuntimeClient(
        "http://runtime.test",
        transport=httpx.MockTransport(ready),
    )

    assert await client.readiness() == {
        "ready": True,
        "runtime": True,
        "kubernetes": True,
        "code": None,
    }

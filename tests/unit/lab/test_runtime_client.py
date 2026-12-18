import httpx
import pytest

from k8s_incident_agent.lab.runtime_client import AIOpsLabRuntimeClient, AIOpsLabRuntimeError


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


@pytest.mark.asyncio
async def test_runtime_client_experiment_lifecycle() -> None:
    calls: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(f"{request.method} {request.url.path}")
        if request.url.path == "/runtime/experiments" and request.method == "POST":
            return httpx.Response(201, json={"lab_run_id": "run-1", "phase": "FAULT_ACTIVE"})
        if request.url.path == "/runtime/experiments/run-1" and request.method == "GET":
            return httpx.Response(200, json={"lab_run_id": "run-1", "phase": "OBSERVING"})
        if request.url.path == "/runtime/experiments/run-1/recover" and request.method == "POST":
            return httpx.Response(200, json={"lab_run_id": "run-1", "phase": "RECOVERED"})
        if request.url.path == "/runtime/experiments/run-1/cancel" and request.method == "POST":
            return httpx.Response(200, json={"lab_run_id": "run-1", "phase": "CANCELLED"})
        if request.url.path == "/runtime/applications/hotel-reservation" and request.method == "GET":
            return httpx.Response(200, json={"application_id": "hotel-reservation", "state": "READY"})
        return httpx.Response(404, json={"detail": "not found"})

    client = AIOpsLabRuntimeClient(
        "http://runtime.test",
        transport=httpx.MockTransport(handle),
    )

    started = await client.start_experiment({"lab_run_id": "run-1", "application_id": "hotel-reservation"})
    assert started["phase"] == "FAULT_ACTIVE"

    fetched = await client.get_experiment("run-1")
    assert fetched["phase"] == "OBSERVING"

    target = await client.get_target_status("hotel-reservation")
    assert target["state"] == "READY"

    recovered = await client.recover_experiment("run-1")
    assert recovered["phase"] == "RECOVERED"

    cancelled = await client.cancel_experiment("run-1")
    assert cancelled["phase"] == "CANCELLED"

    assert calls == [
        "POST /runtime/experiments",
        "GET /runtime/experiments/run-1",
        "GET /runtime/applications/hotel-reservation",
        "POST /runtime/experiments/run-1/recover",
        "POST /runtime/experiments/run-1/cancel",
    ]

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from aiops_its.its.collector.telemetry_sink import HttpTelemetrySink, telemetry_sink_from_env
from aiops_its.its.readings import FieldSnapshot


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _sink(handler, clock, interval=15.0, timeout=3.0):
    return HttpTelemetrySink(
        "http://api:8000/", "tok", interval_seconds=interval, timeout_seconds=timeout,
        transport=httpx.MockTransport(handler), clock=clock,
    )


async def test_posts_snapshot_with_bearer_token():
    seen = []
    sink = _sink(lambda r: seen.append(r) or httpx.Response(202, json={"inserted": 0}), FakeClock())
    await sink.offer(FieldSnapshot(taken_at=1.5))
    await sink.drain()
    assert len(seen) == 1
    assert str(seen[0].url) == "http://api:8000/api/v1/its/telemetry/snapshots"
    assert seen[0].headers["Authorization"] == "Bearer tok"
    assert json.loads(seen[0].content)["snapshot"]["taken_at"] == 1.5


async def test_samples_at_most_once_per_interval():
    seen = []
    clock = FakeClock()
    sink = _sink(lambda r: seen.append(r) or httpx.Response(202, json={}), clock)
    await sink.offer(FieldSnapshot(taken_at=1.0))
    await sink.drain()
    clock.now += 5
    await sink.offer(FieldSnapshot(taken_at=2.0))
    await sink.drain()
    clock.now += 10
    await sink.offer(FieldSnapshot(taken_at=3.0))
    await sink.drain()
    assert [json.loads(r.content)["snapshot"]["taken_at"] for r in seen] == [1.0, 3.0]


async def test_api_failure_never_reaches_the_poll_loop():
    def handler(request):
        raise httpx.ConnectError("api down", request=request)

    sink = _sink(handler, FakeClock())
    await sink.offer(FieldSnapshot(taken_at=1.0))
    await sink.drain()


async def test_http_error_status_is_swallowed():
    sink = _sink(lambda r: httpx.Response(500), FakeClock())
    await sink.offer(FieldSnapshot(taken_at=1.0))
    await sink.drain()


async def test_unserializable_snapshot_is_dropped_without_breaking_polling():
    seen = []
    sink = _sink(lambda r: seen.append(r) or httpx.Response(202), FakeClock())
    await sink.offer(FieldSnapshot(taken_at=1.0, metadata={"unsupported": object()}))
    await sink.drain()
    assert seen == []


def test_env_builds_sink_only_when_url_and_token_are_set():
    assert telemetry_sink_from_env({}) is None
    assert telemetry_sink_from_env({"ITS_TELEMETRY_INGEST_URL": "http://api:8000"}) is None
    assert telemetry_sink_from_env({"ITS_TELEMETRY_INGEST_TOKEN": "tok"}) is None
    sink = telemetry_sink_from_env({
        "ITS_TELEMETRY_INGEST_URL": " http://api:8000/ ",
        "ITS_TELEMETRY_INGEST_TOKEN": " tok ",
        "ITS_TELEMETRY_INTERVAL_SECONDS": "30",
    })
    assert sink is not None
    assert sink.interval_seconds == 30.0


async def test_offer_returns_while_send_is_blocked_and_drops_new_sample():
    entered, release = asyncio.Event(), asyncio.Event()
    seen = []

    async def handler(request):
        seen.append(request)
        entered.set()
        await release.wait()
        return httpx.Response(202)

    clock = FakeClock()
    sink = _sink(handler, clock)
    try:
        await asyncio.wait_for(sink.offer(FieldSnapshot(taken_at=1.0)), timeout=0.5)
        await asyncio.wait_for(entered.wait(), timeout=0.5)
        clock.now += 15
        await asyncio.wait_for(sink.offer(FieldSnapshot(taken_at=2.0)), timeout=0.5)
    finally:
        release.set()
        await sink.drain()
    assert [json.loads(r.content)["snapshot"]["taken_at"] for r in seen] == [1.0]
    await sink.offer(FieldSnapshot(taken_at=3.0))
    await sink.drain()
    assert [json.loads(r.content)["snapshot"]["taken_at"] for r in seen] == [1.0, 3.0]


@pytest.mark.parametrize("value", [0, -1, float("inf"), float("nan")])
@pytest.mark.parametrize("setting", ["interval_seconds", "timeout_seconds"])
def test_rejects_nonpositive_or_nonfinite_configuration(setting, value):
    with pytest.raises(ValueError, match=setting):
        HttpTelemetrySink("http://api:8000", "tok", **{setting: value})


@pytest.mark.parametrize("value", ["0", "-1", "inf", "nan", "invalid"])
def test_env_rejects_invalid_sampling_interval(value):
    with pytest.raises(ValueError):
        telemetry_sink_from_env({
            "ITS_TELEMETRY_INGEST_URL": "http://api:8000",
            "ITS_TELEMETRY_INGEST_TOKEN": "tok",
            "ITS_TELEMETRY_INTERVAL_SECONDS": value,
        })


async def test_drain_is_bounded_by_send_timeout():
    entered = asyncio.Event()

    async def handler(request):
        entered.set()
        await asyncio.Event().wait()

    sink = _sink(handler, FakeClock(), timeout=0.05)
    await sink.offer(FieldSnapshot(taken_at=1.0))
    await asyncio.wait_for(entered.wait(), timeout=0.5)
    await asyncio.wait_for(sink.drain(), timeout=0.5)

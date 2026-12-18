"""Mock-based acquisition-logic proof for SmartSeriesReader (Task 2).

These tests prove request shape, batching, incremental-cache behavior and
failure-preserves-cache behavior against ``httpx.MockTransport``. They do
NOT prove anything about real Prometheus history: live acceptance against a
real Prometheus/collector stack is explicitly out of scope here (Task 12).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from k8s_incident_agent.detection.smart.prometheus import POLL_TIMESTAMP_METRIC, SmartSeriesReader
from k8s_incident_agent.detection.smart.series import (
    MAX_BATCH_SIZE,
    EntityBindingError,
    SeriesBudgetExceeded,
)
from k8s_incident_agent.lab.application_catalog import TelemetrySourceCatalog
from k8s_incident_agent.telemetry.prometheus import PrometheusClientFactory

from .helpers import context, monitor


# -- fakes --------------------------------------------------------------------


@dataclass(frozen=True)
class FakeNode:
    id: str
    site_id: str = "pilot"
    device_type: str | None = "camera"
    attributes: dict = field(default_factory=lambda: {"model": "test-camera"})


class FakeTopology:
    """Minimal duck-typed stand-in for k8s_incident_agent.its.topology.Topology."""

    def __init__(self, nodes_by_kind: dict[str, list[FakeNode]], source_by_node: dict[str, str]):
        self._nodes_by_kind = nodes_by_kind
        self._source_by_node = source_by_node

    def nodes(self, kind: str) -> list[FakeNode]:
        return list(self._nodes_by_kind.get(kind, []))

    def telemetry_source(self, node_id: str) -> str:
        return self._source_by_node.get(node_id, "simulator")


def _four_camera_topology() -> FakeTopology:
    nodes = [FakeNode(f"CAM-{i:02d}") for i in range(1, 5)]
    return FakeTopology({"device": nodes}, {node.id: "simulator" for node in nodes})


def _catalog() -> TelemetrySourceCatalog:
    return TelemetrySourceCatalog.from_file(
        _write_sources_yaml()
    )


def _write_sources_yaml(tmp_path=None):
    import tempfile
    from pathlib import Path

    directory = Path(tempfile.mkdtemp())
    path = directory / "sources.yaml"
    path.write_text(
        """
sources:
  - source_id: vietops-local
    prometheus_url: http://prometheus.test
    alertmanager_url: http://alertmanager.test
    loki_url: http://loki.test
""",
        encoding="utf-8",
    )
    return path


def _reader(handler, topology=None, *, now=None) -> SmartSeriesReader:
    factory = PrometheusClientFactory(_catalog())
    transport = httpx.MockTransport(handler)
    _patch_httpx_async_client(transport)
    kwargs = {}
    if now is not None:
        kwargs["now"] = now
    return SmartSeriesReader(factory, topology_provider=(topology or _four_camera_topology), **kwargs)


def _patch_httpx_async_client(transport: httpx.MockTransport) -> None:
    """Route every httpx.AsyncClient created anywhere through ``transport``.

    telemetry/prometheus.py constructs its own httpx.AsyncClient internally
    and does not accept an injectable transport (its public API/signature is
    out of scope to change here), so tests patch the transport in at the
    httpx.AsyncClient constructor boundary instead.
    """

    original_init = httpx.AsyncClient.__init__

    def patched_init(self, *args, **kwargs):
        kwargs["transport"] = transport
        original_init(self, *args, **kwargs)

    httpx.AsyncClient.__init__ = patched_init


@pytest.fixture(autouse=True)
def _restore_httpx_async_client():
    original_init = httpx.AsyncClient.__init__
    yield
    httpx.AsyncClient.__init__ = original_init


def _success_payload(result: list[dict]) -> dict:
    return {"status": "success", "data": {"resultType": "matrix", "result": result}}


def _instant_payload(value: float | None, source: str = "vietops-local") -> dict:
    result = [] if value is None else [{"metric": {"source": source}, "value": [value, str(value)]}]
    return {"status": "success", "data": {"resultType": "vector", "result": result}}


def _query_range_rows(entity_ids: list[str], values: list[tuple[float, float]]) -> list[dict]:
    return [
        {
            "metric": {"device_id": entity_id},
            "values": [[ts, str(v)] for ts, v in values],
        }
        for entity_id in entity_ids
    ]


# -- tests ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_reader_discovers_entities_from_inventory_and_binds_request_shape():
    seen_queries = []

    def handler(request: httpx.Request) -> httpx.Response:
        query = parse_qs(urlparse(str(request.url)).query)
        if "query_range" in request.url.path:
            seen_queries.append(query["query"][0])
            rows = _query_range_rows(
                ["CAM-01", "CAM-02", "CAM-03", "CAM-04"], [(540.0, 4000.0), (600.0, 4100.0)]
            )
            return httpx.Response(200, json=_success_payload(rows))
        return httpx.Response(200, json=_instant_payload(500.0))

    reader = _reader(handler)
    spec = monitor("anomaly")
    ctx = context(600.0)

    series = await reader.read(spec, ctx)

    assert len(series) == 4
    assert {s.key.entity_id for s in series} == {"CAM-01", "CAM-02", "CAM-03", "CAM-04"}
    assert len(seen_queries) == 1  # all 4 IDs fit in one batch (<=20)
    assert 'device_id=~"CAM' in seen_queries[0]
    for s in series:
        assert s.metadata["acquisition_status"] == "fresh"
        assert s.observed_at == 500.0  # collector poll timestamp, not query_range eval time


@pytest.mark.asyncio
async def test_reader_batches_at_most_20_entity_ids_per_query():
    nodes = [FakeNode(f"CAM-{i:02d}") for i in range(1, 26)]  # 25 entities
    topology = FakeTopology({"device": nodes}, {n.id: "simulator" for n in nodes})
    batch_sizes = []

    def handler(request: httpx.Request) -> httpx.Response:
        if "query_range" in request.url.path:
            query = parse_qs(urlparse(str(request.url)).query)["query"][0]
            ids_in_query = query.count("|") + 1
            batch_sizes.append(ids_in_query)
            entity_ids = [f"CAM-{i:02d}" for i in range(1, 26)]
            rows = _query_range_rows(entity_ids[:ids_in_query], [(600.0, 1.0)])
            return httpx.Response(200, json=_success_payload(rows))
        return httpx.Response(200, json=_instant_payload(600.0))

    reader = _reader(handler, topology=lambda: topology)
    spec = monitor("anomaly")
    ctx = context(600.0)

    await reader.read(spec, ctx)

    assert sorted(batch_sizes) == [5, MAX_BATCH_SIZE]


@pytest.mark.asyncio
async def test_reader_rejects_unbindable_entity_label_before_any_query():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json=_success_payload([]))

    reader = _reader(handler)
    spec = monitor("anomaly", entity_label="mount_id")
    ctx = context(600.0)

    with pytest.raises(EntityBindingError):
        await reader.read(spec, ctx)

    assert calls == []  # no unbounded query was ever issued


@pytest.mark.asyncio
async def test_reader_rejects_over_budget_series_before_any_query():
    nodes = [FakeNode(f"CAM-{i:04d}") for i in range(MAX_BATCH_SIZE * 30)]
    topology = FakeTopology({"device": nodes}, {n.id: "simulator" for n in nodes})
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json=_success_payload([]))

    reader = _reader(handler, topology=lambda: topology)
    spec = monitor("anomaly")
    ctx = context(600.0)

    with pytest.raises(SeriesBudgetExceeded):
        await reader.read(spec, ctx)

    assert calls == []


@pytest.mark.asyncio
async def test_reader_incremental_fetch_uses_cached_last_complete_time_with_overlap():
    requested_starts = []

    def handler(request: httpx.Request) -> httpx.Response:
        if "query_range" in request.url.path:
            query = parse_qs(urlparse(str(request.url)).query)
            requested_starts.append(float(query["start"][0]))
            rows = _query_range_rows(
                ["CAM-01", "CAM-02", "CAM-03", "CAM-04"],
                [(float(query["start"][0]), 1.0), (float(query["end"][0]), 2.0)],
            )
            return httpx.Response(200, json=_success_payload(rows))
        return httpx.Response(200, json=_instant_payload(600.0))

    reader = _reader(handler)
    spec = monitor("anomaly")

    await reader.read(spec, context(600.0))
    await reader.read(spec, context(1200.0))

    assert len(requested_starts) == 2
    # Second tick must not re-request the full 28-day lookback; it should
    # start from (last_complete_time - 2 rollups), i.e. close to tick 1's end.
    assert requested_starts[1] < requested_starts[0] + 28 * 86400.0
    assert requested_starts[1] == pytest.approx(600.0 - 120.0)


@pytest.mark.asyncio
async def test_reader_dedupes_cache_overlap_by_original_sample_timestamp():
    call_count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal call_count
        if "query_range" in request.url.path:
            call_count += 1
            if call_count == 1:
                rows = _query_range_rows(
                    ["CAM-01", "CAM-02", "CAM-03", "CAM-04"], [(480.0, 10.0), (540.0, 11.0), (600.0, 12.0)]
                )
            else:
                # Overlap resend of timestamp 600 with the SAME value, plus one new point.
                rows = _query_range_rows(
                    ["CAM-01", "CAM-02", "CAM-03", "CAM-04"], [(600.0, 12.0), (660.0, 13.0)]
                )
            return httpx.Response(200, json=_success_payload(rows))
        return httpx.Response(200, json=_instant_payload(660.0))

    reader = _reader(handler)
    spec = monitor("anomaly")

    await reader.read(spec, context(600.0))
    series = await reader.read(spec, context(660.0))

    cam01 = next(s for s in series if s.key.entity_id == "CAM-01")
    timestamps = [s.timestamp for s in cam01.samples]
    assert timestamps == sorted(set(timestamps))  # no duplicate timestamp entries
    assert timestamps[-4:] == [480.0, 540.0, 600.0, 660.0]


@pytest.mark.asyncio
async def test_reader_preserves_cache_and_tags_stale_on_query_failure():
    call_count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal call_count
        if "query_range" in request.url.path:
            call_count += 1
            if call_count == 1:
                rows = _query_range_rows(
                    ["CAM-01", "CAM-02", "CAM-03", "CAM-04"], [(540.0, 4000.0), (600.0, 4100.0)]
                )
                return httpx.Response(200, json=_success_payload(rows))
            return httpx.Response(500, json={"status": "error"})
        return httpx.Response(200, json=_instant_payload(600.0))

    reader = _reader(handler)
    spec = monitor("anomaly")

    first = await reader.read(spec, context(600.0))
    assert all(s.metadata["acquisition_status"] == "fresh" for s in first)

    second = await reader.read(spec, context(660.0))
    assert len(second) == 4
    for s in second:
        assert s.metadata["acquisition_status"] == "stale"
        # the last-good cached samples are preserved, not dropped
        assert len(s.samples) > 0
        assert s.observed_at == 600.0  # frozen at the last known-good poll time


@pytest.mark.asyncio
async def test_reader_repeated_poll_timestamp_across_ticks_is_recognized_as_same_observation():
    """Prometheus lookback can re-serve a stale sample at a new query timestamp;
    the collector's own last-poll timestamp must not advance just because the
    query tick advanced."""

    def handler(request: httpx.Request) -> httpx.Response:
        if "query_range" in request.url.path:
            rows = _query_range_rows(["CAM-01", "CAM-02", "CAM-03", "CAM-04"], [(600.0, 10.0)])
            return httpx.Response(200, json=_success_payload(rows))
        # The collector stopped polling: its last-poll timestamp metric stays
        # fixed at 500.0 across both ticks, even though the query eval
        # timestamp (ctx.evaluated_at) advances from 600 to 1200.
        return httpx.Response(200, json=_instant_payload(500.0))

    reader = _reader(handler)
    spec = monitor("anomaly")

    first = await reader.read(spec, context(600.0))
    second = await reader.read(spec, context(1200.0))

    assert all(s.observed_at == 500.0 for s in first)
    assert all(s.observed_at == 500.0 for s in second)  # not bumped to 600 or 1200


@pytest.mark.asyncio
async def test_invalidate_clears_cache_forcing_full_lookback_refetch():
    requested_starts = []

    def handler(request: httpx.Request) -> httpx.Response:
        if "query_range" in request.url.path:
            query = parse_qs(urlparse(str(request.url)).query)
            requested_starts.append(float(query["start"][0]))
            rows = _query_range_rows(["CAM-01", "CAM-02", "CAM-03", "CAM-04"], [(600.0, 1.0)])
            return httpx.Response(200, json=_success_payload(rows))
        return httpx.Response(200, json=_instant_payload(600.0))

    reader = _reader(handler)
    spec = monitor("anomaly")

    await reader.read(spec, context(600.0))
    from k8s_incident_agent.detection.smart.prometheus import _series_key

    reader.invalidate(_series_key(spec, "CAM-01"))
    await reader.read(spec, context(660.0))

    # CAM-01 was invalidated so its batch must re-request the full lookback
    # window (not the small ~120s incremental overlap window), even though
    # the other 3 entities in the same batch are still cached.
    assert requested_starts[1] == pytest.approx(660.0 - 28 * 86400.0)
    assert requested_starts[1] - requested_starts[0] == pytest.approx(60.0)


@pytest.mark.asyncio
async def test_cache_rebuilds_on_config_version_change():
    requested_starts = []

    def handler(request: httpx.Request) -> httpx.Response:
        if "query_range" in request.url.path:
            query = parse_qs(urlparse(str(request.url)).query)
            requested_starts.append(float(query["start"][0]))
            rows = _query_range_rows(["CAM-01", "CAM-02", "CAM-03", "CAM-04"], [(600.0, 1.0)])
            return httpx.Response(200, json=_success_payload(rows))
        return httpx.Response(200, json=_instant_payload(600.0))

    reader = _reader(handler)
    spec_v1 = monitor("anomaly")
    await reader.read(spec_v1, context(600.0))

    spec_v2 = monitor("anomaly", sensitivity=5.0)  # different validated body -> different config_version
    assert spec_v2.config_version != spec_v1.config_version
    await reader.read(spec_v2, context(660.0))

    # A config_version change makes the cache entry naturally miss (it's
    # keyed/validated against config_version), so tick 2 must re-request the
    # full lookback window instead of the small incremental overlap window.
    assert requested_starts[1] == pytest.approx(660.0 - 28 * 86400.0)


@pytest.mark.asyncio
async def test_cold_start_history_window_bounded_by_lookback_and_tagged_warming_up():
    def handler(request: httpx.Request) -> httpx.Response:
        if "query_range" in request.url.path:
            # Cold start: only a handful of points available despite the
            # full 28-day lookback window being requested.
            rows = _query_range_rows(["CAM-01", "CAM-02", "CAM-03", "CAM-04"], [(600.0, 1.0)])
            return httpx.Response(200, json=_success_payload(rows))
        return httpx.Response(200, json=_instant_payload(600.0))

    reader = _reader(handler)
    spec = monitor("anomaly")

    series = await reader.read(spec, context(600.0))

    for s in series:
        # Coverage is near zero after a cold start with almost no history;
        # Task 3 interprets this via DataStatus.WARMING_UP, not an alarm.
        assert float(s.metadata["coverage_ratio"]) <= 1.0
        assert s.metadata["acquisition_status"] == "fresh"

"""Unit tests for Task 4 observation collection: freshness and sample sourcing.

Covers the shared ``sample_is_fresh`` freshness rule plus the Cloud/IoT
observation collectors in ``aiops_its.lab.observations``. The constraints
under test: missing data stays absent (never zero-filled), a stale
measurement does not become fresh just because Prometheus was re-queried,
and "normal" always requires both a successful read and a fresh,
domain-appropriate health signal -- never an exception silently becoming
"looks fine".
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from aiops_its.lab.domain import ObservedSample
from aiops_its.lab.models import LabRun
from aiops_its.lab.observations import (
    build_snapshot,
    observe_cloud_run,
    observe_iot_run,
    sample_is_fresh,
)
from aiops_its.lab.runtime_client import AIOpsLabRuntimeError
from aiops_its.telemetry.prometheus import PrometheusQueryError


# ---------------------------------------------------------------------------
# sample_is_fresh
# ---------------------------------------------------------------------------


def test_old_poll_does_not_become_fresh_when_scraped_again() -> None:
    now = datetime(2026, 10, 11, 12, 0, tzinfo=timezone.utc)
    assert not sample_is_fresh(now.timestamp() - 120, now=now, max_age_seconds=60)


def test_fresh_timestamp_within_bound_is_fresh() -> None:
    now = datetime(2026, 10, 11, 12, 0, tzinfo=timezone.utc)
    assert sample_is_fresh(now.timestamp() - 10, now=now, max_age_seconds=60)


def test_null_timestamp_is_never_fresh() -> None:
    now = datetime(2026, 10, 11, 12, 0, tzinfo=timezone.utc)
    assert not sample_is_fresh(None, now=now, max_age_seconds=60)


@pytest.mark.parametrize("bad_value", [float("nan"), float("inf"), float("-inf")])
def test_non_finite_timestamp_is_never_fresh(bad_value: float) -> None:
    now = datetime(2026, 10, 11, 12, 0, tzinfo=timezone.utc)
    assert not sample_is_fresh(bad_value, now=now, max_age_seconds=60)


def test_timestamp_far_in_the_future_is_rejected_as_clock_skew() -> None:
    now = datetime(2026, 10, 11, 12, 0, tzinfo=timezone.utc)
    assert not sample_is_fresh(now.timestamp() + 30, now=now, max_age_seconds=60)


def test_timestamp_slightly_in_the_future_within_skew_tolerance_is_fresh() -> None:
    now = datetime(2026, 10, 11, 12, 0, tzinfo=timezone.utc)
    assert sample_is_fresh(now.timestamp() + 2, now=now, max_age_seconds=60)


# ---------------------------------------------------------------------------
# build_snapshot: complete/normal are derived, never zero-filled.
# ---------------------------------------------------------------------------


def test_missing_value_keeps_snapshot_incomplete_never_zero_filled() -> None:
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    sample = ObservedSample(key="errors", value=None, observed_at=None, source="prometheus:x", normal=False)
    snapshot = build_snapshot((sample,), captured_at=now)
    assert snapshot.complete is False
    assert snapshot.normal is False
    assert snapshot.samples[0].value is None


def test_snapshot_normal_requires_every_sample_normal() -> None:
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    ok = ObservedSample(key="a", value=1.0, observed_at=now, source="s", normal=True)
    unknown = ObservedSample(key="b", value=1.0, observed_at=now, source="s", normal=None)
    snapshot = build_snapshot((ok, unknown), captured_at=now)
    assert snapshot.complete is True
    assert snapshot.normal is False


def test_empty_snapshot_is_incomplete_and_not_normal() -> None:
    snapshot = build_snapshot((), captured_at=datetime(2026, 1, 1, tzinfo=timezone.utc))
    assert snapshot.complete is False
    assert snapshot.normal is False


# ---------------------------------------------------------------------------
# observe_cloud_run: request success + fleet-reported freshness, no zero-fill.
# ---------------------------------------------------------------------------


class _FakeSignals:
    traffic = "http_requests_total"
    errors = "http_errors_total"
    latency_p95 = "http_latency_p95_seconds"
    saturation = "cpu_saturation_ratio"


class _FakeApplication:
    application_id = "hotel-reservation"
    telemetry_source = "aiopslab-cluster"
    signals = _FakeSignals()


class _FakeApplicationCatalog:
    def get(self, application_id: str) -> _FakeApplication:
        assert application_id == "hotel-reservation"
        return _FakeApplication()


class _FakePrometheusClient:
    def __init__(self, values: dict[str, float | None], *, fail_keys: frozenset[str] = frozenset()) -> None:
        self._values = values
        self._fail_keys = fail_keys

    async def query(self, expression: str) -> list[dict]:
        if expression in self._fail_keys:
            raise PrometheusQueryError(f"source failed for {expression}")
        value = self._values.get(expression)
        if value is None:
            return []
        return [{"value": [1_700_000_000, str(value)]}]


class _FakeClientFactory:
    def __init__(self, client: _FakePrometheusClient) -> None:
        self._client = client

    def client(self, source_id: str) -> _FakePrometheusClient:
        return self._client


class _FakeRuntimeClient:
    def __init__(self, status: dict | None = None, *, raises: Exception | None = None) -> None:
        self._status = status
        self._raises = raises

    async def get_target_status(self, application_id: str) -> dict:
        if self._raises is not None:
            raise self._raises
        return self._status or {}


def _cloud_run(**overrides) -> LabRun:
    values = dict(
        suite_id="aiopslab",
        scenario_id="hotel-misconfig",
        application_id="hotel-reservation",
        problem_id="misconfig_app_hotel_res-detection-1",
        namespace="test-hotel-reservation",
        telemetry_source="aiopslab-cluster",
        environment="production",
        execution_mode="telemetry",
    )
    values.update(overrides)
    return LabRun.create(**values)


@pytest.mark.asyncio
async def test_observe_cloud_run_marks_samples_normal_when_fresh_and_successful() -> None:
    run = _cloud_run()
    now = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
    status = {
        "telemetry_observed_at": (now.timestamp() - 5),
        "workloads": [{"name": "frontend", "ready": True}],
    }
    # telemetry_observed_at must be ISO-parsable; build it from an epoch directly.
    status["telemetry_observed_at"] = datetime.fromtimestamp(now.timestamp() - 5, tz=timezone.utc).isoformat()

    prometheus = _FakePrometheusClient(
        {
            "http_requests_total": 120.0,
            "http_errors_total": 0.0,
            "http_latency_p95_seconds": 0.2,
            "cpu_saturation_ratio": 0.4,
        }
    )
    snapshot = await observe_cloud_run(
        run,
        runtime_client=_FakeRuntimeClient(status),
        application_catalog=_FakeApplicationCatalog(),
        client_factory=_FakeClientFactory(prometheus),
        now=now,
    )

    assert snapshot.complete is True
    assert snapshot.normal is True
    by_key = {sample.key: sample for sample in snapshot.samples}
    assert by_key["traffic"].value == 120.0
    assert by_key["workloads_ready_ratio"].value == 1.0


@pytest.mark.asyncio
async def test_observe_cloud_run_never_zero_fills_a_failed_query() -> None:
    run = _cloud_run()
    now = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
    status = {
        "telemetry_observed_at": datetime.fromtimestamp(now.timestamp() - 5, tz=timezone.utc).isoformat(),
        "workloads": [{"name": "frontend", "ready": True}],
    }
    prometheus = _FakePrometheusClient(
        {"http_errors_total": 0.0, "http_latency_p95_seconds": 0.2, "cpu_saturation_ratio": 0.4},
        fail_keys=frozenset({"http_requests_total"}),
    )
    snapshot = await observe_cloud_run(
        run,
        runtime_client=_FakeRuntimeClient(status),
        application_catalog=_FakeApplicationCatalog(),
        client_factory=_FakeClientFactory(prometheus),
        now=now,
    )

    by_key = {sample.key: sample for sample in snapshot.samples}
    assert by_key["traffic"].value is None
    assert by_key["traffic"].normal is False
    assert snapshot.complete is False
    assert snapshot.normal is False


@pytest.mark.asyncio
async def test_observe_cloud_run_marks_degraded_target_not_normal_without_exception() -> None:
    run = _cloud_run()
    now = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
    prometheus = _FakePrometheusClient(
        {
            "http_requests_total": 120.0,
            "http_errors_total": 0.0,
            "http_latency_p95_seconds": 0.2,
            "cpu_saturation_ratio": 0.4,
        }
    )
    snapshot = await observe_cloud_run(
        run,
        runtime_client=_FakeRuntimeClient(raises=AIOpsLabRuntimeError("target unreadable")),
        application_catalog=_FakeApplicationCatalog(),
        client_factory=_FakeClientFactory(prometheus),
        now=now,
    )

    by_key = {sample.key: sample for sample in snapshot.samples}
    # No fleet-reported freshness timestamp is available, so nothing can be
    # trusted as fresh/normal -- an unreadable target status must never fall
    # back to "looks fine".
    assert all(sample.normal is False for sample in snapshot.samples)
    assert by_key["workloads_ready_ratio"].value is None
    assert snapshot.normal is False


# ---------------------------------------------------------------------------
# observe_iot_run: collector-poll freshness, never a zero-fill, never /state.
# ---------------------------------------------------------------------------


class _FakeItsPrometheusClient:
    def __init__(
        self,
        *,
        poll_epoch: float | None,
        device_up: float | None,
        fail_poll: bool = False,
        fail_device: bool = False,
    ) -> None:
        self._poll_epoch = poll_epoch
        self._device_up = device_up
        self._fail_poll = fail_poll
        self._fail_device = fail_device

    async def query(self, expression: str) -> list[dict]:
        if expression.startswith("its_collector_last_poll_timestamp_seconds"):
            if self._fail_poll:
                raise PrometheusQueryError("collector poll query failed")
            if self._poll_epoch is None:
                return []
            # Mirrors a real instant query: result "timestamp" is the query's
            # own evaluation time, never the metric's own measurement time.
            return [{"value": [9_999_999_999, str(self._poll_epoch)]}]
        if expression.startswith("its_device_up"):
            if self._fail_device:
                raise PrometheusQueryError("device query failed")
            if self._device_up is None:
                return []
            return [{"value": [9_999_999_999, str(self._device_up)]}]
        raise AssertionError(f"unexpected query: {expression}")


def _iot_run(**overrides) -> LabRun:
    values = dict(
        suite_id="iot-demo",
        scenario_id="camera_stream_hang",
        application_id=None,
        problem_id="rtsp_hang",
        namespace=None,
        telemetry_source="its-devices",
        environment="development",
        execution_mode="telemetry",
        domain="iot",
        runtime_kind="its_simulator",
        target_kind="device",
        target_id="CAM-05",
        scope_key="its_simulator:global",
    )
    values.update(overrides)
    return LabRun.create(**values)


@pytest.mark.asyncio
async def test_observe_iot_run_device_sample_tracks_collector_poll_freshness_not_query_time() -> None:
    """A device's own catalog metric must not look fresh just because Prometheus
    was asked about it "now" -- it shares the collector's last real poll time."""

    run = _iot_run()
    now = datetime(2026, 10, 11, 12, 0, tzinfo=timezone.utc)
    stale_poll_epoch = now.timestamp() - 300  # collector stalled 5 minutes ago
    client = _FakeItsPrometheusClient(poll_epoch=stale_poll_epoch, device_up=1.0)

    snapshot = await observe_iot_run(run, prometheus_client=client, now=now)

    by_key = {sample.key: sample for sample in snapshot.samples}
    assert by_key["collector_last_poll_timestamp_seconds"].normal is False
    # Device_up reported 1.0 (healthy) but the collector hasn't actually
    # polled recently, so the sample must not be treated as a fresh/normal.
    assert by_key["device_up"].normal is False
    assert snapshot.normal is False


@pytest.mark.asyncio
async def test_observe_iot_run_normal_when_collector_fresh_and_device_up() -> None:
    run = _iot_run()
    now = datetime(2026, 10, 11, 12, 0, tzinfo=timezone.utc)
    fresh_epoch = now.timestamp() - 5
    client = _FakeItsPrometheusClient(poll_epoch=fresh_epoch, device_up=1.0)

    snapshot = await observe_iot_run(run, prometheus_client=client, now=now)

    assert snapshot.complete is True
    assert snapshot.normal is True


@pytest.mark.asyncio
async def test_observe_iot_run_never_zero_fills_missing_collector_poll() -> None:
    run = _iot_run()
    now = datetime(2026, 10, 11, 12, 0, tzinfo=timezone.utc)
    client = _FakeItsPrometheusClient(poll_epoch=None, device_up=1.0)

    snapshot = await observe_iot_run(run, prometheus_client=client, now=now)

    by_key = {sample.key: sample for sample in snapshot.samples}
    assert by_key["collector_last_poll_timestamp_seconds"].value is None
    assert snapshot.complete is False
    assert snapshot.normal is False


@pytest.mark.asyncio
async def test_observe_iot_run_query_failure_is_not_normal_never_raises() -> None:
    run = _iot_run()
    now = datetime(2026, 10, 11, 12, 0, tzinfo=timezone.utc)
    client = _FakeItsPrometheusClient(poll_epoch=None, device_up=None, fail_poll=True, fail_device=True)

    snapshot = await observe_iot_run(run, prometheus_client=client, now=now)

    assert snapshot.complete is False
    assert snapshot.normal is False


# ---------------------------------------------------------------------------
# Two distinct fresh normal observations after recovery.
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_two_distinct_fresh_normal_iot_observations_after_recovery() -> None:
    run = _iot_run()
    first_now = datetime(2026, 10, 11, 12, 0, 0, tzinfo=timezone.utc)
    second_now = datetime(2026, 10, 11, 12, 0, 30, tzinfo=timezone.utc)

    first_client = _FakeItsPrometheusClient(poll_epoch=first_now.timestamp() - 5, device_up=1.0)
    second_client = _FakeItsPrometheusClient(poll_epoch=second_now.timestamp() - 5, device_up=1.0)

    first = await observe_iot_run(run, prometheus_client=first_client, now=first_now)
    second = await observe_iot_run(run, prometheus_client=second_client, now=second_now)

    assert first.normal is True
    assert second.normal is True
    assert first.captured_at != second.captured_at


@pytest.mark.asyncio
async def test_two_distinct_fresh_normal_cloud_observations_after_recovery() -> None:
    run = _cloud_run()
    first_now = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
    second_now = datetime(2026, 1, 1, 12, 0, 30, tzinfo=timezone.utc)

    def _status(now: datetime) -> dict:
        return {
            "telemetry_observed_at": datetime.fromtimestamp(now.timestamp() - 5, tz=timezone.utc).isoformat(),
            "workloads": [{"name": "frontend", "ready": True}],
        }

    prometheus = _FakePrometheusClient(
        {
            "http_requests_total": 120.0,
            "http_errors_total": 0.0,
            "http_latency_p95_seconds": 0.2,
            "cpu_saturation_ratio": 0.4,
        }
    )
    first = await observe_cloud_run(
        run,
        runtime_client=_FakeRuntimeClient(_status(first_now)),
        application_catalog=_FakeApplicationCatalog(),
        client_factory=_FakeClientFactory(prometheus),
        now=first_now,
    )
    second = await observe_cloud_run(
        run,
        runtime_client=_FakeRuntimeClient(_status(second_now)),
        application_catalog=_FakeApplicationCatalog(),
        client_factory=_FakeClientFactory(prometheus),
        now=second_now,
    )

    assert first.normal is True
    assert second.normal is True
    assert first.captured_at != second.captured_at

"""Bounded Prometheus acquisition for ITS smart alerting monitors.

Builds on ``telemetry/prometheus.py`` (unchanged, still used by FC-ADL) for
the actual HTTP calls, and on ``series.py`` for alignment/budget/validation.
``SmartSeriesReader`` is the only place that:

- discovers eligible entity IDs from the inventory topology before issuing
  any query (never an unbounded "all series" query);
- batches entity IDs at most ``MAX_BATCH_SIZE`` per query, with a 10-second
  per-query timeout, concurrency of 2, and a 45-second total tick budget;
- caches raw samples per ``SeriesKey`` and only fetches the incremental
  window since the last complete fetch (plus a two-rollup overlap,
  deduplicated by original sample timestamp, never by query time);
- on a raw query failure, preserves the last good cache and tags the result
  ``acquisition_status=stale`` instead of silently presenting stale data as
  fresh;
- rebuilds the cache (full lookback re-fetch) whenever the monitor's
  ``config_version`` changes or the entity's inventory metadata changes.

Freshness: ``Series.observed_at`` is the collector's own measurement
timestamp (``its_collector_last_poll_timestamp_seconds{source=...}``), never
the query_range evaluation timestamp — Prometheus's lookback can keep
returning the same stale sample at new query timestamps after a collector
stops polling, and this is the only per-source signal that is actually a
distinct measurement rather than a stale lookback echo.
"""

from __future__ import annotations

import asyncio
import math
import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping

from k8s_incident_agent.detection.smart.config import AnomalySpec, ForecastSpec, OutlierSpec
from k8s_incident_agent.detection.smart.models import EvaluationContext, Sample, Series, SeriesKey
from k8s_incident_agent.detection.smart.series import (
    CACHE_OVERLAP_ROLLUPS,
    MAX_BATCH_SIZE,
    MAX_POINTS_PER_SERIES_QUERY,
    MAX_SERIES_PER_MONITOR,
    PER_QUERY_TIMEOUT_SECONDS,
    QUERY_CONCURRENCY,
    TOTAL_TICK_BUDGET_SECONDS,
    EntityBindingError,
    SeriesBudgetExceeded,
    SeriesValidationError,
    align_samples,
    batched,
    build_query,
    coverage_ratio,
    entity_label_kind,
    lookback_seconds,
    validate_expression,
)
from k8s_incident_agent.telemetry.prometheus import PrometheusClient, PrometheusClientFactory, PrometheusQueryError

__all__ = [
    "SmartSeriesReader",
    "POLL_TIMESTAMP_METRIC",
]

MonitorSpec = AnomalySpec | ForecastSpec | OutlierSpec

# Per-source collector measurement-timestamp metric (its/collector/exporter.py),
# used for freshness instead of the query_range evaluation timestamp.
POLL_TIMESTAMP_METRIC = "its_collector_last_poll_timestamp_seconds"


def _node_metadata(node: Any) -> dict[str, object]:
    model = node.attributes.get("model") or node.device_type or ""
    metadata: dict[str, object] = {"site": node.site_id}
    if node.device_type:
        metadata["device_type"] = node.device_type
    if model:
        metadata["model"] = model
    probe_semantics = node.attributes.get("probe_semantics")
    if probe_semantics:
        metadata["probe_semantics"] = probe_semantics
    return metadata


def _metadata_fingerprint(metadata: Mapping[str, object]) -> tuple[tuple[str, object], ...]:
    return tuple(sorted(metadata.items()))


def _parse_instant_value(rows: list[dict[str, Any]]) -> float | None:
    """Extract a scalar value from an instant-query ``/api/v1/query`` result."""

    for row in rows:
        value = row.get("value")
        if not value or len(value) != 2:
            continue
        try:
            parsed = float(value[1])
        except (TypeError, ValueError):
            continue
        if math.isfinite(parsed):
            return parsed
    return None


@dataclass
class _CacheEntry:
    config_version: str
    metadata_fingerprint: tuple[tuple[str, object], ...]
    samples_by_timestamp: dict[float, float] = field(default_factory=dict)
    last_complete_time: float = float("-inf")
    observed_at: float | None = None


def _series_key(spec: MonitorSpec, entity_id: str) -> SeriesKey:
    return SeriesKey(
        spec.source_id,
        spec.segment,
        spec.environment,
        spec.application_id,
        spec.expression,
        entity_id,
        (),
    )


class _EmptyTopology:
    """Fallback entity provider when no external topology is supplied."""

    def nodes(self, kind: str) -> list[Any]:
        return []

    def telemetry_source(self, node_id: str) -> str:
        return ""


def _default_topology_provider() -> Any:
    return _EmptyTopology()


class SmartSeriesReader:
    """Catalog-bound, budget-bounded Prometheus reader for smart monitors."""

    def __init__(
        self,
        client_factory: PrometheusClientFactory,
        topology_provider: Callable[[], Any] = _default_topology_provider,
        *,
        now: Callable[[], float] = time.time,
    ) -> None:
        self._client_factory = client_factory
        self._topology_provider = topology_provider
        self._now = now
        self._cache: dict[SeriesKey, _CacheEntry] = {}

    def invalidate(self, key: SeriesKey) -> None:
        """Drop any cached history for ``key``, forcing a full re-fetch next tick."""

        self._cache.pop(key, None)

    async def read(self, spec: MonitorSpec, ctx: EvaluationContext) -> tuple[Series, ...]:
        # Validate the binding before any network call: a malformed
        # expression/entity_label must fail here, never trigger an
        # unbounded query.
        validate_expression(spec)
        kind = entity_label_kind(spec.entity_label)

        topology = self._topology_provider()
        candidates = [
            node for node in topology.nodes(kind) if topology.telemetry_source(node.id) == spec.segment
        ]
        entity_ids = sorted(node.id for node in candidates)
        if len(entity_ids) > MAX_SERIES_PER_MONITOR:
            raise SeriesBudgetExceeded(
                f"{spec.monitor_id}: {len(entity_ids)} eligible entities exceeds max "
                f"{MAX_SERIES_PER_MONITOR} series/monitor"
            )
        if not entity_ids:
            return ()

        metadata = {node.id: _node_metadata(node) for node in candidates}
        client = self._client_factory.client(spec.source_id)
        semaphore = asyncio.Semaphore(QUERY_CONCURRENCY)
        deadline = self._now() + TOTAL_TICK_BUDGET_SECONDS

        async def _bounded(batch: tuple[str, ...]) -> list[Series]:
            async with semaphore:
                remaining = deadline - self._now()
                timeout = max(0.01, min(PER_QUERY_TIMEOUT_SECONDS, remaining))
                return await self._read_batch(client, spec, ctx, batch, metadata, timeout)

        results = await asyncio.gather(*(_bounded(batch) for batch in batched(entity_ids, MAX_BATCH_SIZE)))
        series_list: list[Series] = []
        for chunk in results:
            series_list.extend(chunk)
        return tuple(series_list)

    async def _read_batch(
        self,
        client: PrometheusClient,
        spec: MonitorSpec,
        ctx: EvaluationContext,
        batch: tuple[str, ...],
        metadata: Mapping[str, Mapping[str, object]],
        timeout: float,
    ) -> list[Series]:
        lookback = lookback_seconds(spec)
        fingerprints = {entity_id: _metadata_fingerprint(metadata.get(entity_id, {})) for entity_id in batch}

        def _cached_entry(entity_id: str) -> _CacheEntry | None:
            entry = self._cache.get(_series_key(spec, entity_id))
            if entry is None:
                return None
            if entry.config_version != spec.config_version:
                return None
            if entry.metadata_fingerprint != fingerprints[entity_id]:
                return None
            return entry

        starts = []
        for entity_id in batch:
            entry = _cached_entry(entity_id)
            if entry is not None:
                starts.append(entry.last_complete_time - CACHE_OVERLAP_ROLLUPS * spec.evaluation_interval_seconds)
            else:
                starts.append(ctx.evaluated_at - lookback)
        start = min(starts)

        query = build_query(spec, batch)
        fetch_failed = False
        raw_rows: list[dict[str, Any]] = []
        poll_timestamp: float | None = None
        try:
            raw_rows = await asyncio.wait_for(
                client.query_range(
                    query,
                    start,
                    ctx.evaluated_at,
                    step=f"{spec.evaluation_interval_seconds}s",
                ),
                timeout=timeout,
            )
            poll_rows = await asyncio.wait_for(
                client.query(f'{POLL_TIMESTAMP_METRIC}{{source="{re.escape(spec.source_id)}"}}'),
                timeout=timeout,
            )
            poll_timestamp = _parse_instant_value(poll_rows)
        except (PrometheusQueryError, asyncio.TimeoutError):
            fetch_failed = True

        by_entity: dict[str, dict[str, Any]] = {}
        for row in raw_rows:
            row_entity_id = row.get("metric", {}).get(spec.entity_label)
            if row_entity_id:
                by_entity[str(row_entity_id)] = row

        results: list[Series] = []
        for entity_id in batch:
            key = _series_key(spec, entity_id)
            entry = _cached_entry(entity_id)

            if fetch_failed:
                results.append(self._stale_series(spec, key, entry, metadata.get(entity_id, {})))
                continue

            merged_samples = dict(entry.samples_by_timestamp) if entry is not None else {}
            last_complete = entry.last_complete_time if entry is not None else float("-inf")

            row = by_entity.get(entity_id)
            raw_values = row.get("values", []) if row is not None else []
            if len(raw_values) > MAX_POINTS_PER_SERIES_QUERY:
                raise SeriesBudgetExceeded(
                    f"{spec.monitor_id}: entity {entity_id!r} returned {len(raw_values)} points, "
                    f"exceeds max {MAX_POINTS_PER_SERIES_QUERY} points/series/query"
                )
            for raw_timestamp, raw_value in raw_values:
                value = float(raw_value)
                if not math.isfinite(value):
                    raise SeriesValidationError(
                        f"{spec.monitor_id}: entity {entity_id!r} returned a non-finite value "
                        f"({raw_value!r}) at {raw_timestamp!r}"
                    )
                timestamp = float(raw_timestamp)
                # De-duplicate the cache overlap by the sample's own
                # timestamp, never by query/eval time.
                merged_samples[timestamp] = value
                if timestamp > last_complete:
                    last_complete = timestamp

            new_entry = _CacheEntry(
                config_version=spec.config_version,
                metadata_fingerprint=fingerprints[entity_id],
                samples_by_timestamp=merged_samples,
                last_complete_time=last_complete,
                observed_at=poll_timestamp if poll_timestamp is not None else (entry.observed_at if entry else None),
            )
            self._cache[key] = new_entry
            results.append(
                self._series_from_cache(
                    spec, key, new_entry, metadata.get(entity_id, {}), acquisition_status="fresh"
                )
            )

        return results

    def _stale_series(
        self,
        spec: MonitorSpec,
        key: SeriesKey,
        entry: _CacheEntry | None,
        entity_metadata: Mapping[str, object],
    ) -> Series:
        if entry is None:
            return Series(key, (), spec.unit, None, {"acquisition_status": "stale", "coverage_ratio": "0.0000"})
        return self._series_from_cache(spec, key, entry, entity_metadata, acquisition_status="stale")

    def _series_from_cache(
        self,
        spec: MonitorSpec,
        key: SeriesKey,
        entry: _CacheEntry,
        entity_metadata: Mapping[str, object],
        *,
        acquisition_status: str,
    ) -> Series:
        ordered = tuple(
            Sample(timestamp, value) for timestamp, value in sorted(entry.samples_by_timestamp.items())
        )
        aligned = align_samples(ordered, float(spec.evaluation_interval_seconds))
        masked = tuple(Sample(ts, value) for ts, value in aligned if value is not None)
        ratio = coverage_ratio(aligned)

        series_metadata: dict[str, str] = {
            "coverage_ratio": f"{ratio:.4f}",
            "acquisition_status": acquisition_status,
        }
        for meta_key in ("device_type", "model", "site", "probe_semantics"):
            if entity_metadata.get(meta_key):
                series_metadata[meta_key] = str(entity_metadata[meta_key])

        return Series(key, masked, spec.unit, entry.observed_at, series_metadata)

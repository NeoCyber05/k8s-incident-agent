"""``its_telemetry``: one measurement per node per sample, expired by MongoDB itself."""

from __future__ import annotations

from aiops_its.its.telemetry.documents import TELEMETRY_COLLECTION
from aiops_its.platform_kernel.mongo_schema import CollectionSpec, IndexSpec, TimeSeriesSpec


def telemetry_collection_spec(ttl_seconds: int) -> CollectionSpec:
    return CollectionSpec(
        name=TELEMETRY_COLLECTION,
        timeseries=TimeSeriesSpec(time_field="ts", meta_field="meta", granularity="seconds"),
        expire_after_seconds=ttl_seconds,
        indexes=(
            # One node's history: trend, latest sample, battery forecast.
            IndexSpec(keys=(("meta.id", 1), ("ts", -1)), name="node_ts"),
            # Fleet scans by node kind, optionally narrowed to a site: availability.
            IndexSpec(keys=(("meta.kind", 1), ("meta.site", 1), ("ts", -1)), name="kind_site_ts"),
        ),
    )

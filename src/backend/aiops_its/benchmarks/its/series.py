"""In-memory Prometheus stand-in fed by the simulator and production exporter.

Simulator snapshots go through the production exporter
(``FieldMetricsCollector``) so series names and labels are exactly what
Prometheus scrapes. The store answers the instant selector queries issued by
``query_live_state`` through an ``httpx.MockTransport``, so the recovery
verifier and the agent tools run unmodified against simulated telemetry.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
import re
from typing import Any

import httpx

from aiops_its.its.collector.exporter import FieldMetricsCollector

SeriesKey = tuple[str, tuple[tuple[str, str], ...]]

_NAMES_RE = re.compile(r'__name__=~"([^"]+)"')
_SITE_RE = re.compile(r'site="([^"]+)"')


class _FrozenLabels(dict):
    """Read-only label dict: C-speed lookups, mutation raises ``TypeError``."""

    __slots__ = ()

    def _readonly(self, *args: Any, **kwargs: Any) -> None:
        raise TypeError("sample labels are read-only")

    __setitem__ = __delitem__ = __ior__ = _readonly
    update = pop = popitem = clear = setdefault = _readonly


@dataclass(frozen=True)
class Sample:
    name: str
    labels: Mapping[str, str]
    value: float
    # Set only by ``collect_samples``, whose labels are an immutable copy.
    _key: SeriesKey | None = field(default=None, repr=False, compare=False)

    @property
    def key(self) -> SeriesKey:
        if self._key is not None:
            return self._key
        return (self.name, tuple(sorted(self.labels.items())))


def collect_samples(collector: FieldMetricsCollector) -> list[Sample]:
    samples: list[Sample] = []
    for family in collector.collect():
        for raw in family.samples:
            labels = _FrozenLabels(raw.labels)
            samples.append(Sample(
                raw.name, labels, float(raw.value), (raw.name, tuple(sorted(labels.items()))),
            ))
    return samples


def _linear_fit(points: list[tuple[float, float]], now: float) -> tuple[float, float] | None:
    if len(points) < 2:
        return None
    xs = [t - now for t, _ in points]
    ys = [value for _, value in points]
    mean_x = sum(xs) / len(xs)
    mean_y = sum(ys) / len(ys)
    sxx = sum((x - mean_x) ** 2 for x in xs)
    if sxx == 0:
        return None
    slope = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys)) / sxx
    return slope, mean_y - slope * mean_x


def predict_linear(points: list[tuple[float, float]], horizon: float, now: float) -> float | None:
    """PromQL predict_linear: least-squares fit evaluated ``horizon`` seconds after ``now``."""
    fit = _linear_fit(points, now)
    if fit is None:
        return None
    slope, intercept = fit
    return intercept + slope * horizon


def deriv(points: list[tuple[float, float]]) -> float | None:
    """PromQL deriv: per-second least-squares slope."""
    fit = _linear_fit(points, points[-1][0] if points else 0.0)
    return None if fit is None else fit[0]


class SeriesStore:
    def __init__(self, retention_seconds: float = 1200.0) -> None:
        self.retention_seconds = retention_seconds
        self.now = 0.0
        self._current: dict[SeriesKey, Sample] = {}
        self._by_name: dict[str, list[Sample]] = {}
        self._history: dict[SeriesKey, deque[tuple[float, float]]] = {}

    def ingest(self, t: float, samples: Iterable[Sample]) -> None:
        """One scrape: series absent from it are stale (Prometheus staleness markers)."""
        self.now = t
        self._current = {}
        self._by_name = {}
        oldest = t - self.retention_seconds
        for sample in samples:
            key = sample.key
            self._current[key] = sample
            self._by_name.setdefault(sample.name, []).append(sample)
            points = self._history.setdefault(key, deque())
            points.append((t, sample.value))
            while points and points[0][0] < oldest:
                points.popleft()

    def instant(self, name: str) -> list[Sample]:
        return list(self._by_name.get(name, ()))

    def window(self, sample: Sample, seconds: float) -> list[tuple[float, float]]:
        start = self.now - seconds
        return [point for point in self._history.get(sample.key, ()) if point[0] > start]

    def history(self, node_id: str, name: str | None = None) -> dict[str, list[tuple[float, float]]]:
        """Retained points of every series labelled with ``node_id`` (agent telemetry tool).

        ``name`` matches a series name or a catalog metric key; static metadata
        series (``*_info``, ``*_threshold``) are not telemetry and are skipped.
        """
        found: dict[str, list[tuple[float, float]]] = {}
        for (series, labels), points in self._history.items():
            if series.endswith(("_info", "_threshold")):
                continue
            label_map = dict(labels)
            if node_id not in label_map.values():
                continue
            metric = label_map.get("metric")
            if name is not None and name not in (series, metric):
                continue
            found[f"{series}{{metric={metric}}}" if metric else series] = list(points)
        return found

    def prometheus_vector(self, query: str) -> list[dict[str, Any]]:
        """Answer ``{__name__=~"a|b",site="x"}`` selectors; anything else is an empty vector."""
        query = query.strip()
        timestamp_query = query.startswith("timestamp(") and query.endswith(")")
        if timestamp_query:
            query = query[len("timestamp("):-1].strip()
        if not query.lstrip().startswith("{"):
            return []
        names_match = _NAMES_RE.search(query)
        names = set(names_match.group(1).split("|")) if names_match else None
        site_match = _SITE_RE.search(query)
        site = site_match.group(1) if site_match else None
        result = []
        for sample in self._current.values():
            if names is not None and sample.name not in names:
                continue
            if site is not None and sample.labels.get("site") != site:
                continue
            value = self.now if timestamp_query else sample.value
            result.append({"metric": {"__name__": sample.name, **sample.labels}, "value": [self.now, repr(value)]})
        return result

    def transport(self) -> httpx.MockTransport:
        def handler(request: httpx.Request) -> httpx.Response:
            query = request.url.params.get("query", "")
            body = {"status": "success", "data": {"resultType": "vector", "result": self.prometheus_vector(query)}}
            return httpx.Response(200, json=body)

        return httpx.MockTransport(handler)

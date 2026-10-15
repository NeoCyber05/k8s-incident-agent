"""Immutable data contracts shared by the GALA+ stages."""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from datetime import datetime
from types import MappingProxyType
from typing import Any, Literal, Mapping

from pydantic import BaseModel, ConfigDict, Field, field_serializer, field_validator, model_validator


def _freeze_value(value: Any) -> Any:
    if isinstance(value, Mapping):
        return MappingProxyType(
            {
                key: _freeze_value(item)
                for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))
            }
        )
    if isinstance(value, (list, tuple)):
        return tuple(_freeze_value(item) for item in value)
    return value


def _freeze_mapping(values: Mapping[str, Any]) -> Mapping[str, Any]:
    return _freeze_value(values)


def _sorted_unique(values: tuple[str, ...] | list[str]) -> tuple[str, ...]:
    return tuple(sorted(set(values)))


def _ordered_unique(values: tuple[str, ...] | list[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(values))


def _time_key(value: datetime) -> str:
    return value.isoformat()


@dataclass(frozen=True, order=True)
class ServiceKey:
    """Canonical service identity within target, environment, and namespace."""

    target_id: str
    environment: str
    namespace: str
    service_name: str


@dataclass(frozen=True)
class IncidentScope:
    """Target scope identifying the incident's operational environment."""

    target_id: str
    environment: str
    namespace: str
    service: str | None = None


@dataclass(frozen=True)
class MetricPoint:
    timestamp: datetime
    value: float

    def __post_init__(self) -> None:
        if not math.isfinite(self.value):
            raise ValueError("metric values must be finite")


@dataclass(frozen=True)
class MetricSeries:
    series_id: str
    service: ServiceKey
    metric_name: str
    labels: tuple[tuple[str, str], ...]
    points: tuple[MetricPoint, ...]
    evidence_id: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "labels", tuple(sorted((str(k), str(v)) for k, v in self.labels)))
        object.__setattr__(self, "points", tuple(sorted(self.points, key=lambda point: _time_key(point.timestamp))))


@dataclass(frozen=True)
class TraceSpan:
    trace_id: str
    span_id: str
    parent_span_id: str | None
    service: ServiceKey
    operation: str
    started_at: datetime
    duration_ms: float
    error: bool
    evidence_id: str
    kind: str = "unspecified"
    source: Literal["tempo", "its_probe"] = "tempo"

    def __post_init__(self) -> None:
        if not math.isfinite(self.duration_ms) or self.duration_ms < 0:
            raise ValueError("trace duration_ms must be finite and non-negative")


@dataclass(frozen=True)
class LogRecord:
    timestamp: datetime
    service: ServiceKey
    severity: str
    message: str
    labels: tuple[tuple[str, str], ...]
    evidence_id: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "labels", tuple(sorted((str(k), str(v)) for k, v in self.labels)))


@dataclass(frozen=True)
class EdgeObservation:
    caller: ServiceKey
    callee: ServiceKey
    source: Literal["istio", "tempo", "registry", "fcadl"]
    observed_at: datetime
    call_count: int
    error_count: int
    latency_ms: tuple[float, ...]
    evidence_ids: tuple[str, ...]
    propagates_failure: bool
    causal_claim_allowed: bool

    def __post_init__(self) -> None:
        if self.call_count < 0 or self.error_count < 0:
            raise ValueError("edge counts must be non-negative")
        if any(not math.isfinite(value) or value < 0 for value in self.latency_ms):
            raise ValueError("edge latencies must be finite and non-negative")
        object.__setattr__(self, "latency_ms", tuple(sorted(self.latency_ms)))
        object.__setattr__(self, "evidence_ids", _sorted_unique(self.evidence_ids))


@dataclass(frozen=True)
class IncidentSnapshot:
    snapshot_id: str
    alert_id: str
    target_id: str
    environment: str
    namespace: str
    window_start: datetime
    window_end: datetime
    tau: datetime | None
    metrics: tuple[MetricSeries, ...]
    logs: tuple[LogRecord, ...]
    traces: tuple[TraceSpan, ...]
    registry_dependencies: tuple[EdgeObservation, ...]
    base_evidence_ids: tuple[str, ...]
    unavailable_sources: tuple[str, ...]
    tau_source: Literal["fcadl", "baro"] | None = None

    def __post_init__(self) -> None:
        if self.window_end < self.window_start:
            raise ValueError("snapshot window_end must be >= window_start")
        object.__setattr__(
            self,
            "metrics",
            tuple(sorted(self.metrics, key=lambda item: (item.service, item.metric_name, item.labels, item.series_id))),
        )
        object.__setattr__(
            self,
            "logs",
            tuple(sorted(self.logs, key=lambda item: (_time_key(item.timestamp), item.service, item.evidence_id))),
        )
        object.__setattr__(
            self,
            "traces",
            tuple(sorted(self.traces, key=lambda item: (_time_key(item.started_at), item.service, item.trace_id, item.span_id))),
        )
        object.__setattr__(
            self,
            "registry_dependencies",
            tuple(sorted(self.registry_dependencies, key=_edge_key)),
        )
        object.__setattr__(self, "base_evidence_ids", _sorted_unique(self.base_evidence_ids))
        object.__setattr__(self, "unavailable_sources", _sorted_unique(self.unavailable_sources))

    def with_anomaly_time(
        self,
        tau: datetime,
        source: Literal["fcadl", "baro"],
    ) -> IncidentSnapshot:
        base_id = self.snapshot_id.split("+tau:")[0]
        new_id = f"{base_id}+tau:{source}:{int(tau.timestamp())}"
        return replace(self, snapshot_id=new_id, tau=tau, tau_source=source)


def _edge_key(
    edge: EdgeObservation,
) -> tuple[
    ServiceKey,
    ServiceKey,
    str,
    str,
    int,
    int,
    tuple[float, ...],
    tuple[str, ...],
    bool,
    bool,
]:
    return (
        edge.caller,
        edge.callee,
        edge.source,
        _time_key(edge.observed_at),
        edge.call_count,
        edge.error_count,
        edge.latency_ms,
        edge.evidence_ids,
        edge.propagates_failure,
        edge.causal_claim_allowed,
    )


@dataclass(frozen=True)
class ModalityScore:
    service: ServiceKey
    score: float
    rank: int
    evidence_ids: tuple[str, ...]
    features: Mapping[str, float]
    exclusions: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not math.isfinite(self.score):
            raise ValueError("modality score must be finite")
        if self.rank < 1:
            raise ValueError("modality rank must be positive")
        if any(not math.isfinite(value) for value in self.features.values()):
            raise ValueError("modality feature values must be finite")
        object.__setattr__(self, "evidence_ids", _sorted_unique(self.evidence_ids))
        object.__setattr__(self, "features", _freeze_mapping(self.features))
        object.__setattr__(self, "exclusions", _sorted_unique(self.exclusions))


@dataclass(frozen=True)
class ModalityRanking:
    modality: Literal["baro", "fcadl", "strix"]
    status: Literal["ok", "insufficient_data", "failed"]
    items: tuple[ModalityScore, ...]
    reason: str | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        items = tuple(sorted(self.items, key=lambda item: (item.rank, item.service)))
        if len({item.service for item in items}) != len(items):
            raise ValueError("a modality ranking cannot contain a service more than once")
        object.__setattr__(self, "items", items)
        object.__setattr__(self, "metadata", _freeze_mapping(self.metadata))

    def by_name(self, service_name: str) -> ModalityScore:
        return next(item for item in self.items if item.service.service_name == service_name)


@dataclass(frozen=True)
class DependencyGraph:
    nodes: tuple[ServiceKey, ...] = ()
    edges: tuple[EdgeObservation, ...] = ()
    traversable_edges: tuple[EdgeObservation, ...] = ()
    context_edges: tuple[EdgeObservation, ...] = ()

    def __post_init__(self) -> None:
        all_edges = tuple(sorted(self.edges, key=_edge_key))
        traversable = tuple(sorted(self.traversable_edges, key=_edge_key))
        context = tuple(sorted(self.context_edges, key=_edge_key))
        nodes = set(self.nodes)
        for edge in (*all_edges, *traversable, *context):
            nodes.update((edge.caller, edge.callee))
        object.__setattr__(self, "nodes", tuple(sorted(nodes)))
        object.__setattr__(self, "edges", all_edges)
        object.__setattr__(self, "traversable_edges", traversable)
        object.__setattr__(self, "context_edges", context)

    @property
    def outgoing(self) -> Mapping[ServiceKey, tuple[EdgeObservation, ...]]:
        return _adjacency(self.nodes, self.edges, reverse=False)

    @property
    def incoming(self) -> Mapping[ServiceKey, tuple[EdgeObservation, ...]]:
        return _adjacency(self.nodes, self.edges, reverse=True)

    def cause_neighbors(self, service: ServiceKey, depth: int = 1) -> tuple[ServiceKey, ...]:
        """Traverse potential causes (callees/dependencies) up to specified depth."""
        if depth < 1 or depth > 5:
            raise ValueError(f"traversal depth must be between 1 and 5 (got {depth})")
        visited: set[ServiceKey] = set()
        queue: list[tuple[ServiceKey, int]] = [(service, 0)]
        result: list[tuple[int, ServiceKey]] = []

        edges_to_use = self.traversable_edges if self.traversable_edges else self.edges
        out_adj = _adjacency(self.nodes, edges_to_use, reverse=False)

        while queue:
            curr, d = queue.pop(0)
            if d >= depth:
                continue
            for edge in out_adj.get(curr, ()):
                neighbor = edge.callee
                if neighbor != service and neighbor not in visited:
                    visited.add(neighbor)
                    queue.append((neighbor, d + 1))
                    result.append((d + 1, neighbor))

        result.sort(key=lambda item: (item[0], item[1]))
        return tuple(item[1] for item in result)

    def caller_neighbors(self, service: ServiceKey) -> tuple[ServiceKey, ...]:
        """Direct callers (predecessors) of a service, regardless of failure propagation."""
        edges_to_use = self.traversable_edges if self.traversable_edges else self.edges
        in_adj = _adjacency(self.nodes, edges_to_use, reverse=True)
        return tuple(sorted({edge.caller for edge in in_adj.get(service, ()) if edge.caller != service}))

    def blast_radius(self, service: ServiceKey, depth: int = 1) -> tuple[ServiceKey, ...]:
        """Traverse downstream blast radius (callers impacted by failure propagation)."""
        if depth < 1 or depth > 5:
            raise ValueError(f"traversal depth must be between 1 and 5 (got {depth})")
        visited: set[ServiceKey] = set()
        queue: list[tuple[ServiceKey, int]] = [(service, 0)]
        result: list[tuple[int, ServiceKey]] = []

        edges_to_use = self.traversable_edges if self.traversable_edges else self.edges
        in_adj = _adjacency(self.nodes, edges_to_use, reverse=True)

        while queue:
            curr, d = queue.pop(0)
            if d >= depth:
                continue
            for edge in in_adj.get(curr, ()):
                if not edge.propagates_failure:
                    continue
                neighbor = edge.caller
                if neighbor != service and neighbor not in visited:
                    visited.add(neighbor)
                    queue.append((neighbor, d + 1))
                    result.append((d + 1, neighbor))

        result.sort(key=lambda item: (item[0], item[1]))
        return tuple(item[1] for item in result)


def _adjacency(
    nodes: tuple[ServiceKey, ...],
    edges: tuple[EdgeObservation, ...],
    *,
    reverse: bool,
) -> Mapping[ServiceKey, tuple[EdgeObservation, ...]]:
    result: dict[ServiceKey, list[EdgeObservation]] = {node: [] for node in nodes}
    for edge in edges:
        result[edge.callee if reverse else edge.caller].append(edge)
    return MappingProxyType(
        {node: tuple(sorted(items, key=_edge_key)) for node, items in result.items()}
    )


@dataclass(frozen=True)
class FusionCandidate:
    service: ServiceKey
    rank: int
    score: float
    modality_agreement: float = 0.0
    mean_percentile: float = 0.0
    modality_ranks: Mapping[str, int] = field(default_factory=dict)
    evidence_ids: tuple[str, ...] = ()
    confidence: float = 0.0
    confidence_components: Mapping[str, float] = field(default_factory=dict)

    def __post_init__(self) -> None:
        scores = (self.score, self.modality_agreement, self.mean_percentile, self.confidence)
        if any(not math.isfinite(value) for value in scores):
            raise ValueError("fusion scores must be finite")
        if self.rank < 1:
            raise ValueError("fusion rank must be positive")
        if any(not math.isfinite(value) for value in self.confidence_components.values()):
            raise ValueError("confidence components must be finite")
        object.__setattr__(self, "modality_ranks", _freeze_mapping(self.modality_ranks))
        object.__setattr__(self, "evidence_ids", _sorted_unique(self.evidence_ids))
        object.__setattr__(self, "confidence_components", _freeze_mapping(self.confidence_components))

    @property
    def fusion_score(self) -> float:
        return self.score


@dataclass(frozen=True)
class FusionResult:
    status: Literal["ok", "insufficient_data", "failed"] = "ok"
    top_candidates: tuple[FusionCandidate, ...] = ()
    reason: str | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        candidates = tuple(sorted(self.top_candidates, key=lambda item: (item.rank, item.service)))
        if len(candidates) > 3:
            raise ValueError("FusionResult supports at most three top candidates")
        if len({item.service for item in candidates}) != len(candidates):
            raise ValueError("FusionResult cannot contain a service more than once")
        object.__setattr__(self, "top_candidates", candidates)
        object.__setattr__(self, "metadata", _freeze_mapping(self.metadata))

    @property
    def candidates(self) -> tuple[FusionCandidate, ...]:
        return self.top_candidates

    def by_name(self, service_name: str) -> FusionCandidate:
        return next(
            item for item in self.top_candidates if item.service.service_name == service_name
        )


class _FrozenModel(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)


class _FrozenList(list):
    """A JSON-compatible list that rejects standard in-place mutations."""

    def _reject_mutation(self, *args: Any, **kwargs: Any) -> Any:
        raise TypeError("structured output collections are immutable")

    append = clear = extend = insert = pop = remove = reverse = sort = _reject_mutation
    __setitem__ = __delitem__ = __iadd__ = __imul__ = _reject_mutation


class _StructuredOutputModel(_FrozenModel):
    @model_validator(mode="after")
    def freeze_list_collections(self) -> _StructuredOutputModel:
        for name, field_info in type(self).model_fields.items():
            if field_info.annotation == list[str]:
                value = getattr(self, name)
                if not isinstance(value, _FrozenList):
                    object.__setattr__(self, name, _FrozenList(value))
        return self


class DiagnosticBundle(_FrozenModel):
    service: ServiceKey
    bundle_id: str = ""
    window: Mapping[str, str] = Field(default_factory=dict)
    metrics: tuple[MetricSeries, ...] = ()
    logs: tuple[LogRecord, ...] = ()
    trace_spans: tuple[TraceSpan, ...] = ()
    edges: tuple[EdgeObservation, ...] = ()
    cause_paths: tuple[Any, ...] = ()
    blast_radius_paths: tuple[Any, ...] = ()
    supporting_evidence_ids: tuple[str, ...] = ()
    counter_evidence_ids: tuple[str, ...] = ()
    evidence_ids: tuple[str, ...] = ()
    missing_information: tuple[str, ...] = ()
    unavailable_sources: tuple[str, ...] = ()
    window_clipped: bool = False
    omitted_counts: Mapping[str, int] = Field(default_factory=dict)
    prompt_token_estimate: int = 0

    @field_serializer("window", "omitted_counts")
    def serialize_immutable_mappings(
        self,
        value: Mapping[str, Any],
    ) -> dict[str, Any]:
        return dict(value)

    @model_validator(mode="after")
    def freeze_collections(self) -> DiagnosticBundle:
        object.__setattr__(self, "window", _freeze_mapping(self.window))
        object.__setattr__(self, "omitted_counts", _freeze_mapping(self.omitted_counts))
        for name in (
            "supporting_evidence_ids",
            "counter_evidence_ids",
            "evidence_ids",
            "missing_information",
            "unavailable_sources",
        ):
            object.__setattr__(self, name, _sorted_unique(getattr(self, name)))
        object.__setattr__(self, "metrics", tuple(sorted(self.metrics, key=lambda item: (item.service, item.metric_name, item.labels, item.series_id))))
        object.__setattr__(self, "logs", tuple(sorted(self.logs, key=lambda item: (_time_key(item.timestamp), item.service, item.evidence_id))))
        object.__setattr__(self, "trace_spans", tuple(sorted(self.trace_spans, key=lambda item: (_time_key(item.started_at), item.service, item.trace_id, item.span_id))))
        object.__setattr__(self, "edges", tuple(sorted(self.edges, key=_edge_key)))
        if self.prompt_token_estimate < 0 or any(value < 0 for value in self.omitted_counts.values()):
            raise ValueError("bundle budgets and omitted counts must be non-negative")
        return self


@dataclass(frozen=True)
class InvestigationFinding:
    service: ServiceKey
    confidence: float
    evidence_summary: str
    causal_hypothesis: str
    supporting_evidence_ids: tuple[str, ...] = ()
    counter_evidence_ids: tuple[str, ...] = ()
    missing_information: tuple[str, ...] = ()
    next_neighbor_ids: tuple[str, ...] = ()
    rank: int = 1

    def __post_init__(self) -> None:
        if not math.isfinite(self.confidence) or not 0 <= self.confidence <= 1:
            raise ValueError("finding confidence must be finite and between zero and one")
        if self.rank < 1:
            raise ValueError("finding rank must be positive")
        for name in (
            "supporting_evidence_ids",
            "counter_evidence_ids",
            "missing_information",
        ):
            object.__setattr__(self, name, _sorted_unique(getattr(self, name)))
        # Investigator ranks neighbors by priority; keep that order.
        object.__setattr__(self, "next_neighbor_ids", _ordered_unique(self.next_neighbor_ids))


@dataclass(frozen=True)
class InvestigationMemory:
    findings: tuple[InvestigationFinding, ...] = ()
    evaluated_services: tuple[ServiceKey, ...] = ()
    evidence_ids: tuple[str, ...] = ()
    quality_flags: tuple[str, ...] = ()
    input_tokens: int = 0
    output_tokens: int = 0

    def __post_init__(self) -> None:
        object.__setattr__(self, "findings", tuple(sorted(self.findings, key=lambda item: (item.rank, item.service))))
        object.__setattr__(self, "evaluated_services", tuple(sorted(set(self.evaluated_services))))
        object.__setattr__(self, "evidence_ids", _sorted_unique(self.evidence_ids))
        object.__setattr__(self, "quality_flags", _sorted_unique(self.quality_flags))
        if self.input_tokens < 0 or self.output_tokens < 0:
            raise ValueError("token counts must be non-negative")


class InvestigatorOutput(_StructuredOutputModel):
    service: str
    confidence: float = Field(ge=0, le=1)
    evidence_summary: str = Field(max_length=1_500)
    causal_hypothesis: str = Field(max_length=1_500)
    supporting_evidence_ids: list[str]
    counter_evidence_ids: list[str]
    missing_information: list[str]
    next_neighbor_ids: list[str]


class SynthesisOutput(_StructuredOutputModel):
    summary: str = Field(max_length=500)
    root_cause_services: list[str] = Field(default_factory=list)
    confidence: float = Field(default=0.0, ge=0, le=1)
    supporting_evidence_ids: list[str] = Field(default_factory=list)
    counter_evidence_ids: list[str] = Field(default_factory=list)


class RemediationOutput(_StructuredOutputModel):
    suggested_actions: list[str] = Field(default_factory=list)


__all__ = [
    "DependencyGraph",
    "DiagnosticBundle",
    "EdgeObservation",
    "FusionCandidate",
    "FusionResult",
    "IncidentScope",
    "IncidentSnapshot",
    "InvestigationFinding",
    "InvestigationMemory",
    "InvestigatorOutput",
    "LogRecord",
    "MetricPoint",
    "MetricSeries",
    "ModalityRanking",
    "ModalityScore",
    "RemediationOutput",
    "ServiceKey",
    "SynthesisOutput",
    "TraceSpan",
]

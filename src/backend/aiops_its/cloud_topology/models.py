from dataclasses import dataclass, field
from datetime import datetime
import json
import math
from types import MappingProxyType
from typing import Literal, Mapping, Protocol

Quality = Literal['full', 'sampled', 'unavailable', 'stale']
Health = Literal['online', 'degraded', 'critical', 'offline', 'unknown']
Relation = Literal['calls', 'depends_on', 'runs_on', 'redundant_with', 'observes']


def aware(at: datetime | None) -> None:
    if at is not None and (at.tzinfo is None or at.utcoffset() is None):
        raise ValueError('timestamps must be timezone-aware')


@dataclass(frozen=True, order=True)
class CloudScope:
    application_id: str
    environment: str
    namespace: str
    source_id: str

    def __post_init__(self):
        if any(not isinstance(v, str) or not v.strip() or v != v.strip() for v in (self.application_id, self.environment, self.namespace, self.source_id)):
            raise ValueError('identity parts must be non-empty canonical strings')


@dataclass(frozen=True, order=True)
class CloudKey:
    scope: CloudScope
    service_name: str

    def __post_init__(self):
        if not self.service_name or self.service_name != self.service_name.strip():
            raise ValueError('service name must be canonical')


def canonical_id(key: CloudKey) -> str:
    s = key.scope
    return json.dumps([s.application_id, s.environment, s.namespace, s.source_id, key.service_name], separators=(',', ':'), ensure_ascii=False)


@dataclass(frozen=True)
class MetricValue:
    value: float | None
    unit: str
    quality: Quality
    source: str
    observed_at: datetime | None

    def __post_init__(self):
        aware(self.observed_at)
        if self.value is not None and not math.isfinite(self.value):
            raise ValueError('metric must be finite or null')
        if self.quality not in ('full', 'sampled', 'unavailable', 'stale'):
            raise ValueError('invalid metric quality')


@dataclass(frozen=True)
class SourceStatus:
    provider: str
    state: Literal['available', 'partial', 'unavailable', 'stale']
    reason: str | None = None
    observed_at: datetime | None = None

    def __post_init__(self):
        aware(self.observed_at)


@dataclass(frozen=True)
class FieldReference:
    node_id: str
    relation: Literal['observes', 'depends_on']
    evidence_ref: str


@dataclass(frozen=True)
class IncidentReference:
    incident_id: str
    title: str
    status: str
    severity: str
    rca_run_id: str | None = None


@dataclass(frozen=True)
class CloudNode:
    key: CloudKey
    kind: str = 'service'
    display_name: str = ''
    health: Health = 'unknown'
    health_observed_at: datetime | None = None
    reasons: tuple[str, ...] = ()
    metrics: Mapping[str, MetricValue] = field(default_factory=dict)
    field_refs: tuple[FieldReference, ...] = ()
    incidents: tuple[IncidentReference, ...] = ()

    def __post_init__(self):
        aware(self.health_observed_at)
        object.__setattr__(self, 'metrics', MappingProxyType(dict(self.metrics)))


@dataclass(frozen=True)
class CloudEdge:
    source: CloudKey
    target: CloudKey
    relation: Relation
    provenance: Literal['configured', 'observed']
    provider: str
    observed_at: datetime | None
    freshness: Literal['configured', 'fresh', 'stale']
    propagates_failure: bool
    causal_claim_allowed: bool
    evidence_refs: tuple[str, ...] = ()
    metrics: Mapping[str, MetricValue] = field(default_factory=dict)

    def __post_init__(self):
        aware(self.observed_at)
        if self.source.scope != self.target.scope:
            raise ValueError('cloud edges cannot cross scopes')
        if self.provenance == 'configured' and self.causal_claim_allowed:
            raise ValueError('configured edges cannot assert causality')
        object.__setattr__(self, 'metrics', MappingProxyType(dict(self.metrics)))


@dataclass(frozen=True)
class ProviderBatch:
    nodes: tuple[CloudNode, ...]
    edges: tuple[CloudEdge, ...]
    status: SourceStatus
    truncated: bool = False


@dataclass(frozen=True)
class CloudImpact:
    focus: CloudKey
    depth: int
    confirmed_candidates: tuple[CloudKey, ...]
    potential_dependencies: tuple[CloudKey, ...]
    incomplete: bool


@dataclass(frozen=True)
class GraphCoverage:
    total_nodes: int
    total_edges: int
    displayed_nodes: int
    displayed_edges: int
    observed_edges: int
    configured_edges: int
    node_limit: int = 100
    edge_limit: int = 200


@dataclass(frozen=True)
class CloudSnapshot:
    scope: CloudScope
    generated_at: datetime
    window_start: datetime
    window_end: datetime
    nodes: tuple[CloudNode, ...]
    edges: tuple[CloudEdge, ...]
    sources: tuple[SourceStatus, ...]
    revision: str
    topology_revision: str
    truncated: bool
    coverage: GraphCoverage
    impact: CloudImpact | None = None


class CloudProvider(Protocol):
    async def collect(self, scope: CloudScope, start: datetime, end: datetime) -> ProviderBatch: ...

from dataclasses import asdict
from datetime import datetime
import json
from typing import Literal
from pydantic import BaseModel, ConfigDict
from .models import canonical_id, CloudScope, Quality, Health, Relation


class DTO(BaseModel):
    model_config=ConfigDict(extra='forbid',allow_inf_nan=False)


class ScopeDTO(DTO):
    application_id:str
    environment:str
    namespace:str
    source_id:str


class MetricDTO(DTO):
    value:float|None
    unit:str
    quality:Quality
    source:str
    observed_at:datetime|None


class SourceDTO(DTO):
    provider:str
    state:Literal['available','partial','unavailable','stale']
    reason:str|None
    observed_at:datetime|None


class FieldDTO(DTO):
    node_id:str
    relation:Literal['observes','depends_on']
    evidence_ref:str


class IncidentDTO(DTO):
    incident_id:str
    title:str
    status:str
    severity:str
    rca_run_id:str|None


class NodeDTO(DTO):
    id:str
    service_name:str
    kind:str
    display_name:str
    health:Health
    health_observed_at:datetime|None
    reasons:list[str]
    metrics:dict[str,MetricDTO]
    field_refs:list[FieldDTO]
    incidents:list[IncidentDTO]


class EdgeDTO(DTO):
    id:str
    source:str
    target:str
    relation:Relation
    provenance:Literal['configured','observed']
    provider:str
    observed_at:datetime|None
    freshness:Literal['configured','fresh','stale']
    propagates_failure:bool
    causal_claim_allowed:bool
    evidence_refs:list[str]
    metrics:dict[str,MetricDTO]


class ImpactDTO(DTO):
    focus:str
    depth:int
    confirmed_candidates:list[str]
    potential_dependencies:list[str]
    incomplete:bool


class CoverageDTO(DTO):
    total_nodes:int
    total_edges:int
    displayed_nodes:int
    displayed_edges:int
    observed_edges:int
    configured_edges:int
    node_limit:int
    edge_limit:int


class SnapshotDTO(DTO):
    scope:ScopeDTO
    generated_at:datetime
    window_start:datetime
    window_end:datetime
    nodes:list[NodeDTO]
    edges:list[EdgeDTO]
    sources:list[SourceDTO]
    revision:str
    topology_revision:str
    truncated:bool
    coverage:CoverageDTO
    impact:ImpactDTO|None


def edge_id(e):
    return json.dumps([canonical_id(e.source),canonical_id(e.target),e.relation,e.provenance,e.provider],separators=(',',':'))


def to_response(snapshot):
    nodes=[NodeDTO(id=canonical_id(n.key),service_name=n.key.service_name,kind=n.kind,display_name=n.display_name,health=n.health,health_observed_at=n.health_observed_at,reasons=list(n.reasons),metrics={k:asdict(m) for k,m in n.metrics.items()},field_refs=[asdict(f) for f in n.field_refs],incidents=[asdict(i) for i in n.incidents]) for n in snapshot.nodes]
    edges=[EdgeDTO(id=edge_id(e),source=canonical_id(e.source),target=canonical_id(e.target),relation=e.relation,provenance=e.provenance,provider=e.provider,observed_at=e.observed_at,freshness=e.freshness,propagates_failure=e.propagates_failure,causal_claim_allowed=e.causal_claim_allowed,evidence_refs=list(e.evidence_refs),metrics={k:asdict(m) for k,m in e.metrics.items()}) for e in snapshot.edges]
    i=snapshot.impact
    impact=ImpactDTO(focus=canonical_id(i.focus),depth=i.depth,confirmed_candidates=[canonical_id(k) for k in i.confirmed_candidates],potential_dependencies=[canonical_id(k) for k in i.potential_dependencies],incomplete=i.incomplete) if i else None
    return SnapshotDTO(scope=asdict(snapshot.scope),generated_at=snapshot.generated_at,window_start=snapshot.window_start,window_end=snapshot.window_end,nodes=nodes,edges=edges,sources=[asdict(s) for s in snapshot.sources],revision=snapshot.revision,topology_revision=snapshot.topology_revision,truncated=snapshot.truncated,coverage=asdict(snapshot.coverage),impact=impact)

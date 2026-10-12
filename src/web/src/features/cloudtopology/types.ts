export type Quality='full'|'sampled'|'unavailable'|'stale';
export type Health='online'|'degraded'|'critical'|'offline'|'unknown';
export type Relation='calls'|'depends_on'|'runs_on'|'redundant_with'|'observes';
export interface CloudScope { application_id:string; environment:string; namespace:string; source_id:string }
export interface ScopeOption extends CloudScope {display_name:string; capabilities:{runtime:string;calls_provider?:string}}
export interface MetricValue {value:number|null;unit:string;quality:Quality;source:string;observed_at:string|null}
export interface SourceStatus {provider:string;state:'available'|'partial'|'unavailable'|'stale';reason:string|null;observed_at:string|null}
export interface CloudNode {id:string;service_name:string;kind:string;display_name:string;health:Health;health_observed_at:string|null;reasons:string[];metrics:Record<string,MetricValue>;field_refs:{node_id:string;relation:'observes'|'depends_on';evidence_ref:string}[];incidents:{incident_id:string;title:string;status:string;severity:string;rca_run_id:string|null}[]}
export interface CloudEdge {id:string;source:string;target:string;relation:Relation;provenance:'configured'|'observed';provider:string;observed_at:string|null;freshness:'configured'|'fresh'|'stale';propagates_failure:boolean;causal_claim_allowed:boolean;evidence_refs:string[];metrics:Record<string,MetricValue>}
export interface CloudImpact {focus:string;depth:number;confirmed_candidates:string[];potential_dependencies:string[];incomplete:boolean}
export interface CloudSnapshotResponse {scope:CloudScope;generated_at:string;window_start:string;window_end:string;nodes:CloudNode[];edges:CloudEdge[];sources:SourceStatus[];revision:string;topology_revision:string;truncated:boolean;coverage:{total_nodes:number;total_edges:number;displayed_nodes:number;displayed_edges:number;observed_edges:number;configured_edges:number;node_limit:number;edge_limit:number};impact:CloudImpact|null}
export type CloudWindow='1m'|'5m'|'15m';
export const scopeKey=(scope:CloudScope)=>JSON.stringify([scope.application_id,scope.environment,scope.namespace,scope.source_id]);
export const sameScope=(a:CloudScope,b:CloudScope)=>scopeKey(a)===scopeKey(b);

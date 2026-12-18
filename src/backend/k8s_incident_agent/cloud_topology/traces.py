import asyncio
from datetime import datetime, timezone
import math

from .models import CloudKey, CloudEdge, MetricValue, ProviderBatch, SourceStatus


def deduplicate_spans(spans):
    unique = {}
    for span in spans:
        key = (span.trace_id, span.span_id)
        if key in unique and unique[key] != span:
            # Conflicting observations cannot provide trustworthy parentage.
            unique[key] = None
        elif key not in unique:
            unique[key] = span
    return tuple(s for s in unique.values() if s is not None)


class TraceCloudProvider:
    name = 'tempo'
    def __init__(self, catalog, client_factory=None):
        self.catalog, self.client_factory = catalog, client_factory

    async def collect(self, scope, start, end):
        if self.catalog.routing(scope).get('calls_provider') != self.name:
            return ProviderBatch((),(),SourceStatus(self.name,'available','Not selected for this scope'))
        from k8s_incident_agent.agent.gala.identity import CanonicalIdentityResolver
        from k8s_incident_agent.agent.gala.providers import parse_tempo_traces
        from k8s_incident_agent.agent.gala.topology import extract_trace_edges
        from k8s_incident_agent.targets.telemetry import TargetTelemetryClient
        client = self.client_factory(scope) if self.client_factory else TargetTelemetryClient(self.catalog.application_catalog.telemetry_sources.get(scope.source_id),namespace=scope.namespace,timeout_seconds=5)
        aliases = {}
        for name,data in self.catalog._services[scope].items():
            for alias in data.get('aliases',[]): aliases.setdefault(alias,[]).append(name)
        resolver = CanonicalIdentityResolver(target_id=scope.application_id,environment=scope.environment,namespace=scope.namespace,service_names=self.catalog._services[scope],aliases=aliases)
        names = sorted(self.catalog._services[scope])[:100]
        limit = min(20,max(1,100//max(len(names),1)))
        semaphore = asyncio.Semaphore(4)
        async def query(name):
            async with semaphore:
                return await client.query_traces_result(service=name,start=start.isoformat(),end=end.isoformat(),limit=limit)
        results = await asyncio.gather(*(query(n) for n in names))
        failures = [r.unavailable_reason for r in results if r.unavailable_reason]
        traces = {}
        truncated = len(self.catalog._services[scope]) > 100 or any(len(r.traces)>=limit for r in results)
        for result in results:
            for trace in result.traces:
                if trace.get('traceID'): traces.setdefault(trace['traceID'],trace)
        if len(traces)>100: truncated=True
        raw = list(traces.values())[:100]
        parsed = tuple(s for trace in raw for s in parse_tempo_traces(trace,resolver))
        raw_count = sum(len(s.get('spans',[])) for t in raw for b in t.get('batches',[]) for s in b.get('scopeSpans', b.get('instrumentationLibrarySpans',[])))
        skipped = len(parsed) < raw_count
        spans = deduplicate_spans(tuple(s for s in parsed if start <= s.started_at <= end))
        edges=[]
        seconds=(end-start).total_seconds()
        for e in extract_trace_edges(spans):
            fresh=0 <= (end-e.observed_at).total_seconds() <= 60
            quality='sampled' if fresh else 'stale'
            latency=e.latency_ms[min(len(e.latency_ms)-1,math.ceil(.95*len(e.latency_ms))-1)]/1000 if e.latency_ms else None
            metrics={'requests':MetricValue(e.call_count/seconds,'req/s',quality,self.name,e.observed_at),'error_ratio':MetricValue(e.error_count/e.call_count if e.call_count else None,'ratio',quality,self.name,e.observed_at),'latency_p95':MetricValue(latency,'seconds',quality,self.name,e.observed_at)}
            edges.append(CloudEdge(CloudKey(scope,e.caller.service_name),CloudKey(scope,e.callee.service_name),'calls','observed',self.name,e.observed_at,'fresh' if fresh else 'stale',e.propagates_failure and fresh,e.causal_claim_allowed and fresh,e.evidence_ids,metrics))
        partial=bool(failures or skipped or truncated)
        state='partial' if partial else 'available'
        if not spans and failures: state='unavailable'
        reason='Trace budget, skipped identities or partial source' if partial else None
        return ProviderBatch((),tuple(edges),SourceStatus(self.name,state,reason,max((s.started_at for s in spans),default=None)),truncated or skipped)

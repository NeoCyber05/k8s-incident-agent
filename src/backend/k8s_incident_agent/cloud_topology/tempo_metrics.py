import asyncio
import json
from .models import CloudKey, CloudEdge, MetricValue, ProviderBatch, SourceStatus
from .prometheus import read_scalar, http_error_ratio


class TempoMetricsCloudProvider:
    name='tempo_metrics'
    def __init__(self,catalog,client_factory):
        self.catalog,self.client_factory=catalog,client_factory

    async def collect(self,scope,start,end):
        if self.catalog.routing(scope).get('calls_provider')!='tempo_metrics':
            return ProviderBatch((),(),SourceStatus(self.name,'available','Not selected for this scope'))
        client=self.client_factory(scope.source_id)
        # Both sides must carry the agreed identity; external peers stay context-only.
        labels={'cloud_source':scope.source_id,'client_cloud_application':scope.application_id,'server_cloud_application':scope.application_id,'client_deployment_environment':scope.environment,'server_deployment_environment':scope.environment,'client_service_namespace':scope.namespace,'server_service_namespace':scope.namespace}
        selector=','.join(f'{k}={json.dumps(v)}' for k,v in labels.items())
        window=f'{int((end-start).total_seconds())}s'
        grouping='client,server,'+','.join(labels)
        queries={
            'requests':f'sum by({grouping})(rate(traces_service_graph_request_total{{{selector}}}[{window}]))',
            'errors':f'sum by({grouping})(rate(traces_service_graph_request_failed_total{{{selector}}}[{window}]))',
            'latency_p95':f'histogram_quantile(0.95,sum by(le,{grouping})(rate(traces_service_graph_request_server_seconds_bucket{{{selector}}}[{window}])))',
        }
        try:
            results=await asyncio.gather(*(client.query(q) for q in queries.values()))
        except Exception:
            return ProviderBatch((),(),SourceStatus(self.name,'unavailable','Servicegraph query failed'))
        pairs={}
        skipped=False
        for name,rows in zip(queries,results):
            for row in rows:
                tags=row.get('metric',{})
                if any(tags.get(k)!=v for k,v in labels.items()): skipped=True; continue
                source=self.catalog.resolve_name(scope,tags.get('client',''))
                target=self.catalog.resolve_name(scope,tags.get('server',''))
                if not source or not target or source==target: skipped=True; continue
                pair=(source,target)
                if name in pairs.setdefault(pair,{}): skipped=True; pairs[pair][name]=(None,None,'unavailable'); continue
                pairs[pair][name]=read_scalar([row],end)
        edges=[]
        for (source,target),raw in sorted(pairs.items()):
            rate,at,quality=raw.get('requests',(None,None,'unavailable'))
            if rate is None or rate<=0: continue
            ratio=http_error_ratio(raw.get('errors',(None,))[0],rate)
            fresh=quality=='full'
            metric_quality='sampled' if fresh else quality
            latency=raw.get('latency_p95',(None,None,'unavailable'))[0]
            edges.append(CloudEdge(CloudKey(scope,source),CloudKey(scope,target),'calls','observed',self.name,at,'fresh' if fresh else 'stale',fresh and ratio is not None and ratio>0,fresh,('tempo:servicegraph',),{'requests':MetricValue(rate,'req/s',metric_quality,self.name,at),'error_ratio':MetricValue(ratio,'ratio',metric_quality if ratio is not None else 'unavailable',self.name,at),'latency_p95':MetricValue(latency,'seconds',metric_quality if latency is not None else 'unavailable',self.name,at)}))
        state=('partial' if skipped else 'available') if edges else 'unavailable'
        return ProviderBatch((),tuple(edges),SourceStatus(self.name,state,None if state=='available' else 'No complete scoped servicegraph series',max((e.observed_at for e in edges),default=None)),skipped)

from dataclasses import replace
from datetime import datetime, timezone
from .models import ProviderBatch, SourceStatus, MetricValue


class RuntimeCloudProvider:
    name = 'runtime'
    def __init__(self, catalog, runtime_client):
        self.catalog, self.client = catalog, runtime_client

    async def collect(self, scope, start, end):
        routing = self.catalog.routing(scope)
        if routing.get('runtime') == 'local':
            return ProviderBatch((),(),SourceStatus(self.name,'available','Local services use exporter observations'))
        if routing.get('runtime') == 'unavailable':
            return ProviderBatch((),(),SourceStatus(self.name,'unavailable','No target runtime descriptor'))
        try:
            data = await self.client.get_application(scope.application_id)
            if not data or data.get('namespace') != scope.namespace or data.get('application_id',scope.application_id) != scope.application_id:
                raise ValueError('scope mismatch or missing runtime observation')
            at = datetime.fromisoformat(data['checked_at'].replace('Z','+00:00'))
            if at.tzinfo is None: raise ValueError('naive runtime timestamp')
            fresh = 0 <= (end-at).total_seconds() <= 60
            by_name = {w['name']:w for w in data.get('workloads',[]) if isinstance(w.get('ready'),bool)}
            nodes = []
            for node in self.catalog.nodes(scope):
                workload = by_name.get(node.key.service_name)
                if workload:
                    ready = workload['ready']
                    nodes.append(replace(node, health='unknown' if not fresh or ready else 'degraded', health_observed_at=at, reasons=('Workload ready; application health needs telemetry' if ready else 'Workload not ready',), metrics={'workload_ready':MetricValue(float(ready),'ratio','full' if fresh else 'stale','runtime',at)}))
            return ProviderBatch(tuple(nodes),(),SourceStatus(self.name,'available' if fresh else 'stale',None if fresh else 'Runtime observation is older than 60 seconds',at))
        except Exception:
            return ProviderBatch((),(),SourceStatus(self.name,'unavailable','Runtime observation unavailable or invalid'))

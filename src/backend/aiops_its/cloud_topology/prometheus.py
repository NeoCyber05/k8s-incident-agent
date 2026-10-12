import asyncio
from dataclasses import replace
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import re

import httpx
import yaml
from .models import MetricValue, ProviderBatch, SourceStatus


def http_error_ratio(errors, requests):
    if errors is None or requests is None or not math.isfinite(errors) or not math.isfinite(requests) or requests <= 0 or errors < 0:
        return None
    return min(1., errors / requests)


def read_scalar(rows, now):
    if not isinstance(rows, list) or len(rows) != 1:
        return None, None, 'unavailable'
    try:
        timestamp, value = rows[0]['value']
        value = float(value)
        at = datetime.fromtimestamp(float(timestamp), timezone.utc)
        if not math.isfinite(value) or at > now:
            return None, None, 'unavailable'
        return value, at, 'stale' if (now-at).total_seconds() > 60 else 'full'
    except (ValueError, TypeError, KeyError, OverflowError, OSError):
        return None, None, 'unavailable'


class CloudPrometheusClient:
    def __init__(self, source_id, base_url, *, transport=None):
        self.source_id, self.base_url, self.transport = source_id, base_url.rstrip('/'), transport

    async def query(self, expression):
        async with httpx.AsyncClient(timeout=5, transport=self.transport) as client:
            response = await client.get(self.base_url+'/api/v1/query', params={'query':expression})
            response.raise_for_status()
            payload = response.json()
        if not isinstance(payload, dict) or payload.get('status') != 'success' or not isinstance(payload.get('data'), dict) or not isinstance(payload['data'].get('result'), list):
            raise ValueError('invalid Prometheus response')
        return payload['data']['result']


def configured_client_factory(catalog):
    def make(source_id):
        source = catalog.application_catalog.telemetry_sources.get(source_id)
        return CloudPrometheusClient(source_id, str(source.url))
    return make


class CloudQueries:
    def __init__(self, path=None):
        self.queries = yaml.safe_load((path or Path(__file__).resolve().parents[4]/'config/cloud_metric_queries.yaml').read_text(encoding='utf-8'))

    def render(self, family, name, **bindings):
        query = self.queries[family][name]
        for key in re.findall(r'\{([a-z_]+)\}', query):
            value = bindings.get(key)
            if value is None or not str(value):
                raise ValueError('missing metric binding: '+key)
            # PromQL quoted strings: escape rather than collapse identities.
            query = query.replace('{'+key+'}', json.dumps(str(value), ensure_ascii=False)[1:-1])
        return query


class PrometheusCloudProvider:
    name = 'prometheus'
    def __init__(self, catalog, client_factory, clock):
        self.catalog, self.client_factory, self.clock = catalog, client_factory, clock
        self.queries = CloudQueries()
        self.semaphore = asyncio.Semaphore(4)

    async def collect(self, scope, start, end):
        if scope.source_id == 'unavailable':
            return ProviderBatch((), (), SourceStatus(self.name, 'unavailable', 'No telemetry source descriptor'))
        client = self.client_factory(scope.source_id)
        errors = []
        async def query(expression):
            try:
                async with self.semaphore:
                    rows = await client.query(expression)
                return read_scalar(rows, end)
            except (httpx.HTTPError, ValueError, KeyError, TypeError):
                errors.append('query failed')
                return None, None, 'unavailable'
        async def observe(node):
            meta = self.catalog.metadata(scope, node.key.service_name)
            local = self.catalog.routing(scope).get('runtime') == 'local'
            family = 'local' if local else 'aiopslab'
            if local and not (meta.get('job') and meta.get('instance')):
                return node
            names = ['availability','sample_time'] if local else ['requests','error_ratio','latency_p95','sample_time']
            if local and node.kind == 'http':
                names += ['requests','errors','latency_p95']
            if local and node.kind == 'worker':
                names += ['job_throughput','queue_latency']
            values = await asyncio.gather(*(query(self.queries.render(family,name,service=node.key.service_name,job=meta.get('job'),instance=meta.get('instance'),application=scope.application_id,environment=scope.environment,namespace=scope.namespace,source=scope.source_id,window=f'{int((end-start).total_seconds())}s')) for name in names))
            raw = dict(zip(names, values))
            sample_at = None
            if raw['sample_time'][0] is not None:
                try: sample_at = datetime.fromtimestamp(raw['sample_time'][0], timezone.utc)
                except (ValueError, OverflowError, OSError): pass
            fresh = sample_at is not None and 0 <= (end-sample_at).total_seconds() <= 60
            metrics = {}
            units = {'availability':'ratio','requests':'req/s','errors':'req/s','error_ratio':'ratio','latency_p95':'seconds','job_throughput':'jobs/s','queue_latency':'seconds'}
            for name,(value,at,quality) in raw.items():
                if name == 'sample_time': continue
                if at and not fresh: quality='stale'
                metrics[name] = MetricValue(value,units[name],quality,'prometheus',sample_at or at)
            if local and 'requests' in raw:
                ratio = http_error_ratio(raw['errors'][0], raw['requests'][0])
                metrics['error_ratio'] = MetricValue(ratio,'ratio','full' if fresh and ratio is not None else ('stale' if ratio is not None else 'unavailable'),'prometheus',sample_at)
            # Lab recording rules may zero-fill a ratio at no traffic; do not promote it to healthy.
            if not local and metrics['requests'].value in (None, 0):
                metrics['error_ratio'] = MetricValue(None,'ratio','unavailable','prometheus',sample_at)
            health, reasons = 'unknown', ('No fresh health signal',)
            availability = metrics.get('availability')
            ratio = metrics.get('error_ratio')
            if fresh and availability and availability.value == 0 and not meta.get('optional', False):
                health, reasons = 'offline', ('Authoritative scrape is down',)
            elif fresh and ratio and ratio.value is not None:
                health = 'critical' if ratio.value >= .2 else ('degraded' if ratio.value >= .05 else 'online')
                reasons = (f'Fresh HTTP error ratio {ratio.value:.1%}',)
            elif fresh and availability and availability.value == 1:
                health, reasons = 'online', ('Authoritative exporter is reachable',)
            return replace(node, health=health, health_observed_at=sample_at, reasons=reasons, metrics=metrics)
        nodes = tuple(await asyncio.gather(*(observe(n) for n in self.catalog.nodes(scope))))
        available = [m for n in nodes for m in n.metrics.values() if m.value is not None and m.quality == 'full']
        stale = [m for n in nodes for m in n.metrics.values() if m.quality == 'stale']
        state = 'partial' if errors or (available and any(n.health=='unknown' for n in nodes)) else 'available'
        if not available: state = 'stale' if stale else 'unavailable'
        return ProviderBatch(nodes, (), SourceStatus(self.name,state,'Some metrics are absent or failed' if state != 'available' else None,max((m.observed_at for m in available if m.observed_at),default=None)))

from datetime import datetime, timezone, timedelta
import httpx
import pytest


@pytest.mark.parametrize('errors,requests,expected', [(2,10,.2),(0,10,0.),(None,10,None),(0,0,None),(float('nan'),10,None)])
def test_ratio_never_invents_normal(errors, requests, expected):
    from k8s_incident_agent.cloud_topology.prometheus import http_error_ratio
    assert http_error_ratio(errors, requests) == expected


@pytest.mark.asyncio
async def test_transport_malformed_and_stale_samples():
    from k8s_incident_agent.cloud_topology.prometheus import CloudPrometheusClient, read_scalar
    now = datetime.now(timezone.utc)
    client = CloudPrometheusClient('local', 'http://example', transport=httpx.MockTransport(lambda r: httpx.Response(200, text='broken')))
    with pytest.raises(ValueError):
        await client.query('up')
    assert read_scalar([{'value':[now.timestamp(), 'NaN']}], now)[0] is None
    v, at, quality = read_scalar([{'value':[(now-timedelta(minutes=10)).timestamp(), '1']}], now)
    assert v == 1 and quality == 'stale' and at < now
    assert read_scalar([], now)[0] is None
    assert read_scalar([{'value':[now.timestamp(),'1']}, {'value':[now.timestamp(),'2']}], now)[0] is None


@pytest.mark.asyncio
async def test_optional_down_is_unknown_and_partial_metrics_preserved():
    from k8s_incident_agent.cloud_topology.prometheus import PrometheusCloudProvider
    from k8s_incident_agent.cloud_topology.models import CloudScope, CloudNode, CloudKey
    from k8s_incident_agent.cloud_topology.catalog import CloudCatalog
    s = CloudScope('app','dev','ns','local')
    c = CloudCatalog({'applications':{'app':{'environments':{'dev':{'namespaces':['ns']}},'services':{'worker':{'kind':'worker','cloud':{'optional':True,'job':'w','instance':'w:9101'}}}}}}, {'scopes':{'app':{'environments':{'dev':{'ns':{'source_id':'local','runtime':'local'}}}}}})
    at = datetime.now(timezone.utc)
    class Client:
        async def query(self, q):
            return [{'value':[at.timestamp(),'0']}] if q.startswith('up') else []
    provider = PrometheusCloudProvider(c, lambda _: Client(), lambda:at)
    result = await provider.collect(s,at-timedelta(minutes=5),at)
    assert result.nodes[0].health == 'unknown'
    assert result.nodes[0].metrics['availability'].value == 0

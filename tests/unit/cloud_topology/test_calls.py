from datetime import datetime, timezone, timedelta
import pytest


@pytest.mark.asyncio
async def test_jaeger_query_bounds_and_deduplication():
    from aiops_its.cloud_topology.catalog import load_cloud_catalog
    from aiops_its.cloud_topology.jaeger import JaegerCloudProvider
    from aiops_its.targets.telemetry import TraceQueryResult
    c=load_cloud_catalog(); s=c.resolve_scope('hotel-reservation','benchmark','test-hotel-reservation')
    at=datetime.now(timezone.utc); start=at-timedelta(minutes=5)
    trace={'traceID':'t','processes':{'a':{'serviceName':'frontend'},'b':{'serviceName':'geo'}},'spans':[{'spanID':'a','processID':'a','operationName':'call','startTime':int(at.timestamp()*1e6)-1000,'duration':1000},{'spanID':'b','processID':'b','operationName':'work','startTime':int(at.timestamp()*1e6)-900,'duration':500,'references':[{'refType':'CHILD_OF','traceID':'t','spanID':'a'}]}]}
    queries=[]
    class Client:
        async def query_traces_result(self,**kwargs):
            queries.append(kwargs); return TraceQueryResult((trace,))
    result=await JaegerCloudProvider(c,lambda _:Client()).collect(s,start,at)
    assert len(result.edges)==1
    assert result.edges[0].metrics['requests'].value == 1/300
    assert result.edges[0].metrics['requests'].quality=='sampled'
    assert queries[0]['start']==str(int(start.timestamp()*1e6))


@pytest.mark.asyncio
async def test_tempo_rejects_unscoped_series():
    from aiops_its.cloud_topology.catalog import load_cloud_catalog
    from aiops_its.cloud_topology.tempo_metrics import TempoMetricsCloudProvider
    c=load_cloud_catalog(); s=c.resolve_scope('aiops-its-local','development','development'); at=datetime.now(timezone.utc)
    class Client:
        async def query(self,_): return [{'metric':{'client':'aiops-its-api','server':'sample-service'},'value':[at.timestamp(),'3']}]
    result=await TempoMetricsCloudProvider(c,lambda _:Client()).collect(s,at-timedelta(minutes=5),at)
    assert result.edges==()
    assert result.status.state=='unavailable'

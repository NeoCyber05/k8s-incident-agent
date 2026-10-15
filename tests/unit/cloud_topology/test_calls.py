from datetime import datetime, timezone, timedelta
import pytest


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

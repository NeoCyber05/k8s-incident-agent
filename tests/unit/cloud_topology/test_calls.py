from datetime import datetime, timezone, timedelta
import pytest


@pytest.mark.asyncio
async def test_tempo_rejects_unscoped_series():
    from k8s_incident_agent.cloud_topology.catalog import load_cloud_catalog
    from k8s_incident_agent.cloud_topology.tempo_metrics import TempoMetricsCloudProvider
    c=load_cloud_catalog(); s=c.resolve_scope('k8s-incident-agent-local','development','development'); at=datetime.now(timezone.utc)
    class Client:
        async def query(self,_): return [{'metric':{'client':'k8s-incident-agent-api','server':'sample-service'},'value':[at.timestamp(),'3']}]
    result=await TempoMetricsCloudProvider(c,lambda _:Client()).collect(s,at-timedelta(minutes=5),at)
    assert result.edges==()
    assert result.status.state=='unavailable'

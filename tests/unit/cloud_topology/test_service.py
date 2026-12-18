import asyncio
from datetime import datetime,timezone,timedelta
import pytest


@pytest.mark.asyncio
async def test_singleflight_cache_and_focus_does_not_change_provider_query():
    from k8s_incident_agent.cloud_topology.catalog import load_cloud_catalog
    from k8s_incident_agent.cloud_topology.models import ProviderBatch,SourceStatus
    from k8s_incident_agent.cloud_topology.service import CloudTopologyService
    c=load_cloud_catalog(); s=c.resolve_scope('k8s-incident-agent-local','development','development'); now=datetime.now(timezone.utc)
    class P:
        name='test'; calls=0
        async def collect(self,*args):
            self.calls+=1; await asyncio.sleep(.01)
            return ProviderBatch((),(),SourceStatus('test','available',observed_at=now))
    p=P(); service=CloudTopologyService(c,[p],None,lambda:now)
    one,two=await asyncio.gather(service.snapshot(s,300,'sample-service'),service.snapshot(s,300,'k8s-incident-agent-api'))
    assert p.calls==1
    assert one.impact.focus != two.impact.focus
    assert one.topology_revision==two.topology_revision
    with pytest.raises(TypeError): one.nodes[0].metrics['fake']=None


@pytest.mark.asyncio
async def test_failed_refresh_marks_old_evidence_stale():
    from k8s_incident_agent.cloud_topology.catalog import load_cloud_catalog
    from k8s_incident_agent.cloud_topology.models import ProviderBatch,SourceStatus,MetricValue
    from k8s_incident_agent.cloud_topology.service import CloudTopologyService
    from dataclasses import replace
    c=load_cloud_catalog(); s=c.resolve_scope('k8s-incident-agent-local','development','development'); clock=[datetime.now(timezone.utc)]
    class P:
        name='test'; fail=False
        async def collect(self,*args):
            if self.fail: raise TimeoutError()
            node=c.nodes(s)[0]
            return ProviderBatch((replace(node,health='critical',health_observed_at=clock[0],metrics={'error_ratio':MetricValue(.5,'ratio','full','test',clock[0])}),),(),SourceStatus('test','available',observed_at=clock[0]))
    p=P(); service=CloudTopologyService(c,[p],None,lambda:clock[0])
    before=await service.snapshot(s,300)
    p.fail=True; clock[0]+=timedelta(seconds=16)
    after=await service.snapshot(s,300)
    assert after.nodes[0].health=='unknown'
    assert after.nodes[0].metrics['error_ratio'].quality=='stale'
    assert after.nodes[0].metrics['error_ratio'].observed_at==before.nodes[0].metrics['error_ratio'].observed_at
    assert after.sources[-1].state=='stale'

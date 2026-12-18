from datetime import datetime, timezone, timedelta
import pytest


@pytest.mark.asyncio
@pytest.mark.parametrize('payload,state', [({},'unavailable'), ({'namespace':'wrong','checked_at':'2026-10-08T00:00:00Z'},'unavailable'), ({'namespace':'test-hotel-reservation','checked_at':'2020-01-01T00:00:00Z','workloads':[]},'stale')])
async def test_runtime_requires_matching_namespace_and_fresh_observation(payload,state):
    from k8s_incident_agent.cloud_topology.runtime import RuntimeCloudProvider
    from k8s_incident_agent.cloud_topology.catalog import load_cloud_catalog
    c=load_cloud_catalog()
    s=c.resolve_scope('hotel-reservation','benchmark','test-hotel-reservation')
    class Client:
        async def get_application(self,_): return payload
    at=datetime.now(timezone.utc)
    result=await RuntimeCloudProvider(c,Client()).collect(s,at-timedelta(minutes=5),at)
    assert result.status.state==state
    assert not any(n.health=='online' for n in result.nodes)

from datetime import datetime, timezone
import pytest


@pytest.mark.parametrize('provenance,freshness,relation,confirmed,potential', [('observed','fresh','calls',True,False),('observed','stale','calls',False,False),('configured','configured','depends_on',False,True),('configured','configured','calls',False,False),('observed','fresh','redundant_with',False,False)])
def test_impact_uses_reverse_eligible_edges_only(provenance,freshness,relation,confirmed,potential):
    from k8s_incident_agent.cloud_topology.models import CloudScope,CloudKey,CloudNode,CloudEdge
    from k8s_incident_agent.cloud_topology.impact import compute_impact
    s=CloudScope('app','dev','ns','local'); a,b=CloudKey(s,'a'),CloudKey(s,'b')
    edge=CloudEdge(a,b,relation,provenance,'test',datetime.now(timezone.utc),freshness,True,provenance=='observed')
    impact=compute_impact((CloudNode(a),CloudNode(b)),(edge,),b,3)
    assert (a in impact.confirmed_candidates)==confirmed
    assert (a in impact.potential_dependencies)==potential
    assert b not in impact.confirmed_candidates

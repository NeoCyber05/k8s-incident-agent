from datetime import datetime, timezone


def reused_spans():
    from k8s_incident_agent.agent.gala.models import ServiceKey, TraceSpan
    at = datetime.now(timezone.utc)
    return tuple(TraceSpan(t,s,p,ServiceKey('app','dev','ns',name),'query',at,10.,False,f'{t}:{s}') for t,a,b in [('t1','a','b'),('t2','c','d')] for s,p,name in [('p',None,a),('c','p',b)])


def test_parents_are_trace_scoped():
    from k8s_incident_agent.agent.gala.topology import extract_trace_edges
    edges=extract_trace_edges(reused_spans())
    assert {(e.caller.service_name,e.callee.service_name) for e in edges} == {('a','b'),('c','d')}


def test_dedup_is_trace_scoped():
    from k8s_incident_agent.cloud_topology.traces import deduplicate_spans
    spans=reused_spans()
    assert len(deduplicate_spans(spans+spans))==4

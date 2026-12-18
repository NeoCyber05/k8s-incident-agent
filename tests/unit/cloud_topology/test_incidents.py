def test_same_service_in_other_namespace_cannot_match_incident():
    from k8s_incident_agent.cloud_topology.models import CloudScope
    from k8s_incident_agent.cloud_topology.incidents import match_alert_key
    s=CloudScope('hotel-reservation','benchmark','test-hotel-reservation','aiopslab-cluster')
    labels={'application_id':'hotel-reservation','environment':'benchmark','namespace':'test-social-network','service':'frontend','telemetry_source':'aiopslab-cluster'}
    assert match_alert_key(labels,s,frozenset({'frontend'})) is None
    labels['namespace']=s.namespace
    assert match_alert_key(labels,s,frozenset({'frontend'})).service_name=='frontend'
    labels['telemetry_source']='wrong'
    assert match_alert_key(labels,s,frozenset({'frontend'})) is None

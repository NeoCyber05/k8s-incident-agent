import json
from datetime import datetime, timezone

import pytest


def test_namespace_and_source_are_identity_boundaries():
    from k8s_incident_agent.cloud_topology.models import CloudKey, CloudScope, canonical_id
    a = CloudKey(CloudScope('hotel', 'benchmark', 'ns-a', 'cluster'), 'frontend')
    b = CloudKey(CloudScope('hotel', 'benchmark', 'ns-b', 'cluster'), 'frontend')
    assert canonical_id(a) != canonical_id(b)
    assert json.loads(canonical_id(a)) == ['hotel', 'benchmark', 'ns-a', 'cluster', 'frontend']


def test_metrics_reject_nonfinite_and_naive_time():
    from k8s_incident_agent.cloud_topology.models import MetricValue
    with pytest.raises(ValueError):
        MetricValue(float('nan'), 'ratio', 'full', 'prometheus', datetime.now(timezone.utc))
    with pytest.raises(ValueError):
        MetricValue(1, 'ratio', 'full', 'prometheus', datetime.now())


def test_empty_identity_rejected():
    from k8s_incident_agent.cloud_topology.models import CloudScope
    with pytest.raises(ValueError):
        CloudScope('', 'dev', 'dev', 'local')

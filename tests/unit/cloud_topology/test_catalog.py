from pathlib import Path
from datetime import datetime, timezone

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[3]


def catalog():
    from k8s_incident_agent.cloud_topology.catalog import CloudCatalog
    from k8s_incident_agent.lab.application_catalog import load_configured_application_catalog
    return CloudCatalog.from_files(ROOT / 'config/service_catalog.yaml', ROOT / 'config/cloud_topology.yaml', load_configured_application_catalog())


def test_all_apps_and_descriptor_services_are_selectable():
    c = catalog()
    assert {'k8s-incident-agent-local', 'hotel-reservation', 'social-network'} == {s.application_id for s in c.list_scopes()}
    s = c.resolve_scope('hotel-reservation', 'benchmark', 'test-hotel-reservation')
    assert {'frontend', 'reservation', 'search'} <= {n.key.service_name for n in c.nodes(s)}
    assert c.resolve_name(s, 'hotel-geo-service') == 'geo'
    with pytest.raises(ValueError):
        c.resolve_scope('hotel-reservation', 'benchmark', 'test-social-network')


@pytest.mark.asyncio
async def test_local_full_stack_and_configured_edges():
    c = catalog()
    s = c.resolve_scope('k8s-incident-agent-local', 'development', 'development')
    at = datetime.now(timezone.utc)
    batch = await c.collect(s, at, at)
    assert {'mongo', 'postgres', 'tempo', 'rca-worker', 'sample-service'} <= {n.key.service_name for n in batch.nodes}
    assert all(n.health == 'unknown' for n in batch.nodes)
    assert all(not e.causal_claim_allowed for e in batch.edges)


def test_dangling_relation_and_ambiguous_alias_rejected(tmp_path):
    from k8s_incident_agent.cloud_topology.catalog import CloudCatalog
    services = {'applications': {'app': {'environments': {'dev': {'namespaces': ['ns']}}, 'services': {'a': {'aliases': ['same']}, 'b': {'aliases': ['same']}}}}}
    sp, tp = tmp_path / 's.yaml', tmp_path / 't.yaml'
    sp.write_text(yaml.safe_dump(services))
    tp.write_text(yaml.safe_dump({'scopes': {'app': {'environments': {'dev': {'ns': {'source_id': 'local', 'runtime': 'local'}}}}}}))
    c = CloudCatalog.from_files(sp, tp, None)
    s = c.resolve_scope('app', 'dev', 'ns')
    assert c.resolve_name(s, 'same') is None
    tp.write_text(yaml.safe_dump({'relations': {'app': [{'source': 'a', 'target': 'missing', 'relation': 'calls', 'evidence_ref': 'test'}]}}))
    with pytest.raises(ValueError):
        CloudCatalog.from_files(sp, tp, None)

import pytest


def test_empty_mapping_does_not_invent_physical_dependency():
    from aiops_its.cloud_topology.catalog import load_cloud_catalog
    from aiops_its.cloud_topology.field_links import resolve_field_links
    c=load_cloud_catalog(); s=c.resolve_scope('aiops-its-local','development','development')
    assert resolve_field_links(s,c,{})=={}


def test_dangling_physical_node_rejected():
    from aiops_its.cloud_topology.catalog import load_cloud_catalog
    from aiops_its.cloud_topology.field_links import resolve_field_links
    c=load_cloud_catalog(); s=c.resolve_scope('aiops-its-local','development','development')
    c.topology['field_links']=[{'application_id':s.application_id,'environment':s.environment,'namespace':s.namespace,'service':'its-simulator','node_id':'missing','relation':'observes','evidence_ref':'test'}]
    with pytest.raises(ValueError): resolve_field_links(s,c,{})

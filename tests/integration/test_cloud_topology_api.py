from fastapi import FastAPI
from fastapi.testclient import TestClient


def client():
    from aiops_its.cloud_topology.api import cloud_topology_router
    from aiops_its.cloud_topology.catalog import load_cloud_catalog
    from aiops_its.cloud_topology.service import CloudTopologyService
    from datetime import datetime,timezone
    app=FastAPI(); app.include_router(cloud_topology_router)
    app.state.cloud_topology_service=CloudTopologyService(load_cloud_catalog(),[],None,lambda:datetime.now(timezone.utc))
    return TestClient(app)


def test_scope_errors_and_snapshot_schema():
    c=client(); scopes=c.get('/api/v1/topology/cloud/scopes').json()
    assert len(scopes['items'])>=4
    params={'application_id':'aiops-its-local','environment':'development','namespace':'development','service':'sample-service'}
    response=c.get('/api/v1/topology/cloud',params=params)
    assert response.status_code==200
    body=response.json()
    assert body['impact']['focus'] in {n['id'] for n in body['nodes']}
    assert {'coverage','sources','revision','topology_revision','window_start','window_end'} <= body.keys()
    assert c.get('/api/v1/topology/cloud',params={**params,'namespace':'wrong'}).status_code==422
    assert c.get('/api/v1/topology/cloud',params={**params,'application_id':'missing'}).status_code==404
    assert c.get('/api/v1/topology/cloud',params={**params,'service':'missing'}).status_code==404
    assert c.get('/api/v1/topology/cloud',params={**params,'window':'2h'}).status_code==422
    assert c.get('/api/v1/topology/cloud',params={**params,'depth':6}).status_code==422

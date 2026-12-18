from datetime import datetime,timezone
import pytest
pytest.importorskip("sqlalchemy")
from tests.mongo_seed import seed, flush
from k8s_incident_agent.platform_kernel.mongo import commit_unit


@pytest.mark.asyncio
async def test_open_incident_with_resolved_alert_is_context_only():
    from sqlalchemy.ext.asyncio import async_sessionmaker,create_async_engine
    from k8s_incident_agent.platform_kernel.database import Base
    from k8s_incident_agent.alerts.persistence import AlertRecordModel
    from k8s_incident_agent.chat_sessions.persistence import IncidentCaseModel,IncidentAlertModel
    from k8s_incident_agent.cloud_topology.catalog import load_cloud_catalog
    from k8s_incident_agent.cloud_topology.incidents import IncidentCloudReader
    c=load_cloud_catalog(); s=c.resolve_scope('hotel-reservation','benchmark','test-hotel-reservation'); at=datetime.now(timezone.utc)
    engine=create_async_engine('sqlite+aiosqlite:///:memory:')
    async with engine.begin() as conn: await conn.run_sync(Base.metadata.create_all)
    factory=async_sessionmaker(engine,expire_on_commit=False)
    async with factory() as db:
        await seed(db, AlertRecordModel(id='a',fingerprint='a',alert_name='Error',service='frontend',environment='benchmark',severity='critical',status='RESOLVED',starts_at=at,labels={'application_id':s.application_id,'namespace':s.namespace,'environment':s.environment,'service':'frontend','telemetry_source':s.source_id},annotations={},content_hash='a'))
        await seed(db, IncidentCaseModel(id='i',correlation_key='test:a',title='Old error',status='OPEN',primary_target_id=s.application_id,opened_at=at))
        await db.flush()
        await seed(db, IncidentAlertModel(incident_id='i',alert_id='a',fingerprint='a',resolved_at=at))
        await flush(db)
    result=await IncidentCloudReader(factory,c).read(s,('frontend',))
    assert len(result.nodes)==1
    assert result.nodes[0].health=='unknown'
    assert result.nodes[0].incidents[0].severity=='unknown'
    assert result.status.state=='available'
    await engine.dispose()

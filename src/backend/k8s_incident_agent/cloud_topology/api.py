from datetime import datetime,timezone
from typing import Literal
from fastapi import APIRouter,Request,Query,HTTPException
from .catalog import load_cloud_catalog
from .schemas import SnapshotDTO,ScopeDTO,to_response
from .service import CloudTopologyService

cloud_topology_router=APIRouter(prefix='/api/v1/topology/cloud',tags=['cloud-topology'])


def build_cloud_service(session_factory=None):
    from k8s_incident_agent.targets.client import TargetRuntimeClient
    from .prometheus import PrometheusCloudProvider,configured_client_factory
    from .runtime import RuntimeCloudProvider
    from .traces import TraceCloudProvider
    from .tempo_metrics import TempoMetricsCloudProvider
    catalog=load_cloud_catalog(); clock=lambda:datetime.now(timezone.utc)
    factory=configured_client_factory(catalog)
    incident_reader=None
    if session_factory is not None:
        from .incidents import IncidentCloudReader
        incident_reader=IncidentCloudReader(session_factory,catalog)
    return CloudTopologyService(catalog,[RuntimeCloudProvider(catalog,TargetRuntimeClient()),PrometheusCloudProvider(catalog,factory,clock),TraceCloudProvider(catalog),TempoMetricsCloudProvider(catalog,factory)],incident_reader,clock)


def get_service(request):
    return request.app.state.cloud_topology_service


@cloud_topology_router.get('/scopes')
async def scopes(request:Request):
    service=get_service(request)
    return {'items':[{**ScopeDTO.model_validate(s,from_attributes=True).model_dump(),'display_name':service.catalog.applications[s.application_id].get('display_name',s.application_id),'capabilities':service.catalog.routing(s)} for s in await service.list_scopes()]}


@cloud_topology_router.get('',response_model=SnapshotDTO)
async def snapshot(request:Request,application_id:str,environment:str,namespace:str,window:Literal['1m','5m','15m']='5m',service:str|None=None,depth:int=Query(1,ge=1,le=5)):
    topology=get_service(request)
    try:
        scope=topology.catalog.resolve_scope(application_id,environment,namespace)
        result=await topology.snapshot(scope,{'1m':60,'5m':300,'15m':900}[window],service,depth)
    except KeyError:
        raise HTTPException(404,'Application or service not found')
    except ValueError:
        raise HTTPException(422,'Invalid application scope')
    return to_response(result)

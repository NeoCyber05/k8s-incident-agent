import asyncio
from collections import OrderedDict
from dataclasses import replace
from datetime import timedelta
import hashlib
import json

from .models import ProviderBatch,SourceStatus,CloudKey,CloudSnapshot,GraphCoverage,canonical_id
from .impact import compute_impact
from .schemas import edge_id,to_response


def stale_batch(batch,reason):
    nodes=tuple(replace(n,health='unknown',reasons=('Cached evidence is stale',),metrics={k:replace(m,quality='stale') for k,m in n.metrics.items()}) for n in batch.nodes)
    edges=tuple(replace(e,freshness='stale',propagates_failure=False,causal_claim_allowed=False,metrics={k:replace(m,quality='stale') for k,m in e.metrics.items()}) for e in batch.edges)
    return ProviderBatch(nodes,edges,replace(batch.status,state='stale',reason=reason),batch.truncated)


class CloudTopologyService:
    def __init__(self,catalog,providers,incident_reader,clock):
        self.catalog,self.providers,self.incident_reader,self.clock=catalog,tuple(providers),incident_reader,clock
        self.cache=OrderedDict(); self.inflight={}; self.last_good=OrderedDict()
        self.provider_timeout=5.

    async def list_scopes(self): return self.catalog.list_scopes()

    async def _refresh(self,key):
        scope,window=key; now=self.clock(); start=now-timedelta(seconds=window)
        prior=self.last_good.get(key,{})
        good=dict(prior)
        async def collect(provider):
            name=getattr(provider,'name',provider.__class__.__name__)
            try:
                batch=await asyncio.wait_for(provider.collect(scope,start,now),self.provider_timeout)
                if batch.status.state in ('available','partial'):
                    good[name]=(now,batch)
                    return batch
                failure=batch
            except Exception:
                failure=ProviderBatch((),(),SourceStatus(name,'unavailable','Provider timed out or could not be read'))
            old=prior.get(name)
            if old and (now-old[0]).total_seconds()<=300:
                return stale_batch(old[1],'Refresh failed; cached evidence is stale')
            return failure
        catalog=await self.catalog.collect(scope,start,now)
        providers=list(self.providers)
        if self.incident_reader:
            reader=self.incident_reader
            class IncidentProvider:
                name='incidents'
                async def collect(_,s,a,b): return await reader.read(s,tuple(n.key.service_name for n in catalog.nodes))
            providers.append(IncidentProvider())
        batches=(catalog,*await asyncio.gather(*(collect(p) for p in providers)))
        self.last_good[key]=good; self.last_good.move_to_end(key)
        self.cache[key]=(now,start,batches); self.cache.move_to_end(key)
        while len(self.cache)>32: self.cache.popitem(last=False)
        while len(self.last_good)>32: self.last_good.popitem(last=False)
        return self.cache[key]

    async def snapshot(self,scope,window_seconds,focus_service=None,depth=1):
        if window_seconds not in (60,300,900) or depth not in range(1,6): raise ValueError('invalid window/depth')
        if scope not in self.catalog.list_scopes(): raise ValueError('unknown scope')
        focus=None
        if focus_service:
            name=self.catalog.resolve_name(scope,focus_service)
            if not name: raise KeyError(focus_service)
            focus=CloudKey(scope,name)
        key=(scope,window_seconds); entry=self.cache.get(key); now=self.clock()
        if entry is None or not 0 <= (now-entry[0]).total_seconds()<15:
            task=self.inflight.get(key)
            if task is None:
                task=asyncio.create_task(self._refresh(key)); self.inflight[key]=task
                def release(done):
                    if self.inflight.get(key) is done: self.inflight.pop(key,None)
                    if not done.cancelled(): done.exception()
                task.add_done_callback(release)
            entry=await asyncio.shield(task)
        generated,start,batches=entry
        nodes={n.key:n for n in batches[0].nodes}; edges={}; sources=[]
        incomplete=False
        for batch in batches:
            sources.append(batch.status)
            incomplete |= batch.truncated or batch.status.state in ('unavailable','stale','partial')
            for n in batch.nodes:
                if n.key.scope!=scope or n.key not in nodes: incomplete=True; continue
                prev=nodes[n.key]
                # Catalog owns kind/name; newer health observations win. Unknown runtime readiness does not erase metrics health.
                health=prev.health; health_at=prev.health_observed_at; reasons=prev.reasons
                if n.health_observed_at and (health_at is None or n.health_observed_at>=health_at) and (n.health!='unknown' or batch.status.state=='stale'):
                    health,health_at,reasons=n.health,n.health_observed_at,n.reasons
                nodes[n.key]=replace(prev,health=health,health_observed_at=health_at,reasons=reasons,metrics={**prev.metrics,**n.metrics},incidents=n.incidents or prev.incidents,field_refs=n.field_refs or prev.field_refs)
            for e in batch.edges:
                if e.source in nodes and e.target in nodes: edges[edge_id(e)]=e
                else: incomplete=True
        all_nodes=tuple(sorted(nodes.values(),key=lambda n:n.key)); all_edges=tuple(edges[k] for k in sorted(edges))
        # Age evidence at projection time, even while the raw snapshot cache is valid.
        all_nodes=tuple(replace(n,health='unknown',reasons=('Health evidence is older than 60 seconds',),metrics={k:replace(m,quality='stale') if m.observed_at and (now-m.observed_at).total_seconds()>60 else m for k,m in n.metrics.items()}) if n.health_observed_at and (now-n.health_observed_at).total_seconds()>60 else n for n in all_nodes)
        all_edges=tuple(replace(e,freshness='stale',propagates_failure=False,causal_claim_allowed=False) if e.provenance=='observed' and e.observed_at and (now-e.observed_at).total_seconds()>60 else e for e in all_edges)
        truncated=len(all_nodes)>100 or len(all_edges)>200
        impact=compute_impact(all_nodes,all_edges,focus,depth,incomplete or truncated) if focus else None
        pinned=set((focus,)) if focus else set()
        if impact: pinned.update(impact.confirmed_candidates); pinned.update(impact.potential_dependencies)
        chosen=tuple(sorted(all_nodes,key=lambda n:(n.key not in pinned,n.health not in ('critical','offline','degraded'),n.key))[:100])
        keys={n.key for n in chosen}
        chosen_edges=tuple(sorted((e for e in all_edges if e.source in keys and e.target in keys),key=lambda e:(focus not in (e.source,e.target) if focus else False,e.provenance!='observed',edge_id(e)))[:200])
        coverage=GraphCoverage(len(all_nodes),len(all_edges),len(chosen),len(chosen_edges),sum(e.provenance=='observed' for e in all_edges),sum(e.provenance=='configured' for e in all_edges))
        topology=json.dumps([sorted(canonical_id(n.key) for n in chosen),sorted(edge_id(e) for e in chosen_edges)],separators=(',',':'))
        topology_revision=hashlib.sha256(topology.encode()).hexdigest()[:16]
        result=CloudSnapshot(scope,generated,start,generated,chosen,chosen_edges,tuple(sources),'',topology_revision,truncated,coverage,impact)
        revision=hashlib.sha256(to_response(result).model_dump_json().encode()).hexdigest()[:16]
        return replace(result,revision=revision)

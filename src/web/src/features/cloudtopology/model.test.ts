import {expect,it} from 'vitest';
import {cloudFixture,recoveredWithOpenIncidentFixture} from './fixtures';
import {buildScene,trafficLevel,formatMetric,connectedIds,serviceTier,sortServices,NODE_WIDTH,NODE_HEIGHT,heatLevel,healthCounts,matchesHealth,ingressRate} from './model';
it('does not animate stale calls or recovered nodes',()=>{
  const scene=buildScene(recoveredWithOpenIncidentFixture);
  expect(scene.nodes.every(n=>!n.data.pulse)).toBe(true);
  expect(scene.edges.filter(e=>e.data!.edge.freshness==='stale').every(e=>!e.animated)).toBe(true);
});
it('lays out disconnected nodes by role without overlap and keeps cyclic edges intact',()=>{
  const template=cloudFixture.nodes[0];
  const nodes=[{...template,id:'gateway',service_name:'frontend'},{...template,id:'business',service_name:'search'},{...template,id:'cache',service_name:'memcached-rate'},...Array.from({length:12},(_,i)=>({...template,id:'worker-'+i,service_name:'worker-'+i,kind:'worker'}))];
  const edges=[{...cloudFixture.edges[0],id:'cycle-a',source:'gateway',target:'business'},{...cloudFixture.edges[0],id:'cycle-b',source:'business',target:'gateway'}];
  const scene=buildScene({...cloudFixture,nodes,edges});
  expect(scene.tiers.map(t=>t.id)).toEqual(['gateway','services','data','infrastructure']);
  expect(serviceTier(nodes[2])).toBe('data');
  for(const a of scene.nodes)for(const b of scene.nodes){
    if(a.id!==b.id)expect(Math.abs(a.position.x-b.position.x)>=NODE_WIDTH||Math.abs(a.position.y-b.position.y)>=NODE_HEIGHT).toBe(true);
  }
  expect(new Set(scene.nodes.filter(n=>n.data.node.kind==='worker').map(n=>n.position.x)).size).toBeGreaterThan(1);
  expect(scene.edges.map(e=>[e.source,e.target])).toEqual([['gateway','business'],['business','gateway']]);
  const shuffled=buildScene({...cloudFixture,nodes:[...nodes].reverse(),edges});
  expect(new Map(shuffled.nodes.map(n=>[n.id,n.position]))).toEqual(new Map(scene.nodes.map(n=>[n.id,n.position])));
  const pinned=new Map([['business',{x:999,y:888}]]);
  expect(buildScene({...cloudFixture,nodes,edges},pinned).nodes.find(n=>n.id==='business')?.position).toEqual({x:999,y:888});
});
it('keeps missing metrics last in both sort directions and prioritizes severe health',()=>{
  const nodes=[{...cloudFixture.nodes[0],id:'low',metrics:{requests:{...cloudFixture.nodes[0].metrics.requests,value:1}}},{...cloudFixture.nodes[0],id:'high',health:'critical' as const,metrics:{requests:{...cloudFixture.nodes[0].metrics.requests,value:50}}},cloudFixture.nodes[2]];
  expect(sortServices(nodes,'requests').map(n=>n.id)).toEqual(['low','high',nodes[2].id]);
  expect(sortServices(nodes,'requests',true).map(n=>n.id)).toEqual(['high','low',nodes[2].id]);
  expect(sortServices(nodes,'health')[0].id).toBe('high');
});
it('preserves direction and positions across metric polls',()=>{
  const a=buildScene(cloudFixture),b=buildScene({...cloudFixture,revision:'new',nodes:cloudFixture.nodes.map(n=>({...n,metrics:{}}))});
  expect(a.nodes.map(n=>n.position)).toEqual(b.nodes.map(n=>n.position));
  expect(a.edges[0].source).toBe(cloudFixture.edges[0].source);
  expect(connectedIds(cloudFixture,cloudFixture.nodes[1].id).size).toBe(2);
});
it('distinguishes missing, sampled, ratio and seconds units',()=>{
  expect(trafficLevel(null)).toBe(1);
  expect(trafficLevel(1500)).toBe(5);
  expect(formatMetric(undefined)).toBe('—');
  expect(formatMetric({value:.2,unit:'ratio',quality:'full',source:'test',observed_at:null})).toBe('20.0%');
  expect(formatMetric({value:.012,unit:'seconds',quality:'sampled',source:'test',observed_at:null})).toBe('12 ms · mẫu');
});
it('grades metrics against heat thresholds and summarises health',()=>{
  const m=(value:number|null,unit='ratio')=>({value,unit,quality:'full' as const,source:'t',observed_at:null});
  expect(heatLevel('error_ratio',m(.002))).toBe('ok');
  expect(heatLevel('error_ratio',m(.02))).toBe('warn');
  expect(heatLevel('error_ratio',m(.05))).toBe('critical');
  expect(heatLevel('latency_p95',m(1.2,'seconds'))).toBe('critical');
  expect(heatLevel('latency_p95',m(.4,'seconds'))).toBe('warn');
  expect(heatLevel('requests',m(3,'req/s'))).toBe('ok');
  expect(heatLevel('requests',m(null))).toBe('none');
  expect(heatLevel('requests',undefined)).toBe('none');
  expect(healthCounts(cloudFixture.nodes)).toEqual({online:2,degraded:0,critical:0,unknown:1});
  expect(matchesHealth({...cloudFixture.nodes[0],health:'offline'},'critical')).toBe(true);
  expect(matchesHealth(cloudFixture.nodes[0],'degraded')).toBe(false);
  expect(ingressRate(cloudFixture.nodes)).toEqual({gateways:0,reporting:0,value:null,sampled:false});
  const gateway={...cloudFixture.nodes[0],service_name:'frontend',metrics:{requests:{value:4,unit:'req/s',quality:'sampled' as const,source:'t',observed_at:null}}};
  expect(ingressRate([gateway])).toEqual({gateways:1,reporting:1,value:4,sampled:true});
  expect(ingressRate([{...gateway,metrics:{requests:{...gateway.metrics.requests,value:0,quality:'full' as const}}}])).toEqual({gateways:1,reporting:1,value:0,sampled:false});
});

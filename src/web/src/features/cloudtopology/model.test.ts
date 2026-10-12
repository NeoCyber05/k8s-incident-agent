import {expect,it} from 'vitest';
import {cloudFixture,recoveredWithOpenIncidentFixture} from './fixtures';
import {buildScene,trafficLevel,formatMetric,connectedIds} from './model';
it('does not animate stale calls or recovered nodes',()=>{
  const scene=buildScene(recoveredWithOpenIncidentFixture);
  expect(scene.nodes.every(n=>!n.data.pulse)).toBe(true);
  expect(scene.edges.filter(e=>e.data!.edge.freshness==='stale').every(e=>!e.animated)).toBe(true);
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

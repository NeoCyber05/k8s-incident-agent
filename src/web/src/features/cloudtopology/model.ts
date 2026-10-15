import {MarkerType} from '@xyflow/react';
import type {Node,Edge} from '@xyflow/react';
import type {CloudNode,CloudEdge,CloudSnapshotResponse,MetricValue,Health} from './types';

export const healthLabel:Record<Health,string>={online:'Hoạt động',degraded:'Suy giảm',critical:'Lỗi nghiêm trọng',offline:'Mất kết nối',unknown:'Chưa rõ'};
export const healthColor:Record<Health,string>={online:'#56bd91',degraded:'#efb54c',critical:'#f0645f',offline:'#f0645f',unknown:'#8996a5'};
export const metricLabel:Record<string,string>={requests:'Lưu lượng',error_ratio:'Tỷ lệ lỗi',latency_p95:'P95',availability:'Exporter',workload_ready:'Workload',job_throughput:'Công việc',queue_latency:'Chờ xử lý'};
export function formatMetric(metric?:MetricValue):string {
  if(metric?.value==null||!Number.isFinite(metric.value))return '—';
  const v=metric.value;
  const text=metric.unit==='ratio'?(v*100).toFixed(1)+'%':metric.unit==='seconds'?(v*1000).toLocaleString('vi-VN',{maximumFractionDigits:1})+' ms':v.toLocaleString('vi-VN',{maximumFractionDigits:1})+' '+metric.unit;
  return text+(metric.quality==='sampled'?' · mẫu':metric.quality==='stale'?' · cũ':'');
}
export const NODE_WIDTH=232;
export const NODE_HEIGHT=96;
export type ServiceTier='gateway'|'services'|'data'|'infrastructure';
export const tierLabel:Record<ServiceTier,string>={gateway:'Gateway / Ingress',services:'Dịch vụ nghiệp vụ',data:'Dữ liệu / Cache',infrastructure:'Hạ tầng / Workers'};
export function serviceTier(node:CloudNode):ServiceTier {
  const name=node.service_name.toLowerCase();
  if(node.kind==='database'||/(^|[-_])(mongodb|mongo|postgres|mysql|redis|memcached|cassandra)([-_]|$)/.test(name))return 'data';
  if(node.kind==='reverse_proxy'||/^(frontend|nginx(?:-thrift)?|api-gateway|gateway|ingress)$/.test(name))return 'gateway';
  if(['worker','telemetry','collector','field_gateway'].includes(node.kind))return 'infrastructure';
  return 'services';
}
export type ServiceSort='name'|'health'|'requests'|'error_ratio'|'latency_p95';
export function sortServices(nodes:CloudNode[],key:ServiceSort,descending=false) {
  const severity:Record<Health,number>={critical:0,offline:1,degraded:2,unknown:3,online:4};
  const value=(node:CloudNode):number|null=>{
    if(key==='health')return severity[node.health];
    const metric=node.metrics[key];
    return metric&&metric.quality!=='unavailable'&&metric.value!==null&&Number.isFinite(metric.value)?metric.value:null;
  };
  return [...nodes].sort((a,b)=>{
    const names=a.display_name.localeCompare(b.display_name,'vi')||a.id.localeCompare(b.id);
    if(key==='name')return descending?-names:names;
    const av=value(a),bv=value(b);
    if(av===null||bv===null)return av===bv?names:av===null?1:-1;
    return (descending?bv-av:av-bv)||names;
  });
}
export const trafficLevel=(value:number|null)=>value==null||value<=0?1:value<10?2:value<100?3:value<1000?4:5;
export type ServiceFlowNode=Node<{node:CloudNode;pulse:boolean;dimmed?:boolean;impact?:'observed'|'potential'},'service'>;
export type ServiceFlowEdge=Edge<{edge:CloudEdge}>;
export function connectedIds(snapshot:CloudSnapshotResponse,id:string){const result=new Set([id]);snapshot.edges.forEach(e=>{if(e.source===id)result.add(e.target);if(e.target===id)result.add(e.source);});return result;}

export function buildScene(snapshot:CloudSnapshotResponse,positions?:Map<string,{x:number;y:number}>){
  // Arrange by service role, including disconnected nodes. Real edges retain their
  // direction and provenance; visual tiers do not assert a dependency or a DAG.
  const layout=new Map<string,{x:number;y:number}>();
  const tiers:{id:ServiceTier;x:number;y:number;width:number;height:number;count:number}[]=[];
  let x=24;
  for(const id of ['gateway','services','data','infrastructure'] as const){
    const items=snapshot.nodes.filter(n=>serviceTier(n)===id).sort((a,b)=>a.id.localeCompare(b.id));
    if(!items.length)continue;
    const rows=Math.min(5,items.length);
    const columns=Math.ceil(items.length/rows);
    const width=columns*(NODE_WIDTH+40)-40;
    tiers.push({id,x:x-16,y:0,width:width+32,height:rows*(NODE_HEIGHT+44)+40,count:items.length});
    items.forEach((n,i)=>layout.set(n.id,{x:x+Math.floor(i/rows)*(NODE_WIDTH+40),y:68+(i%rows)*(NODE_HEIGHT+44)}));
    x+=width+100;
  }
  const nodes:ServiceFlowNode[]=snapshot.nodes.map(node=>{
    const at=node.health_observed_at?Date.parse(node.health_observed_at):0;
    const pulse=['critical','offline','degraded'].includes(node.health)&&at>0&&Date.now()-at<=60000&&Date.now()>=at;
    return {id:node.id,type:'service',position:positions?.get(node.id)??layout.get(node.id)!,data:{node,pulse},ariaLabel:node.display_name+' · '+healthLabel[node.health],width:NODE_WIDTH,height:NODE_HEIGHT};
  });
  const edges:ServiceFlowEdge[]=snapshot.edges.map(edge=>{
    const rate=edge.metrics.requests?.value??null;
    const faulty=edge.freshness==='fresh'&&(edge.metrics.error_ratio?.value??0)>=.05;
    const color=faulty?healthColor.critical:edge.provenance==='observed'&&edge.freshness==='fresh'?'#648eaa':'#607080';
    const dash=edge.freshness==='stale'?'3 7':edge.relation==='redundant_with'?'8 4 2 4':edge.provenance==='configured'||edge.relation==='runs_on'?'6 5':undefined;
    return {id:edge.id,source:edge.source,target:edge.target,data:{edge},type:'smoothstep',animated:edge.provenance==='observed'&&edge.freshness==='fresh'&&rate!==null&&rate>0,markerEnd:{type:MarkerType.ArrowClosed,color,width:14,height:14},style:{stroke:color,strokeWidth:trafficLevel(rate),strokeDasharray:dash},label:edge.provenance==='observed'?formatMetric(edge.metrics.requests):edge.relation,labelStyle:{fill:'#8996a5',fontSize:10},labelBgStyle:{fill:'var(--token-surface)',fillOpacity:.94},labelBgPadding:[5,3] as [number,number],labelBgBorderRadius:3,ariaLabel:edge.relation+' · '+edge.provider};
  });
  return {nodes,edges,tiers,topologyRevision:snapshot.topology_revision};
}

export type HeatLevel='none'|'ok'|'warn'|'critical';
// error_ratio is a 0..1 ratio, latency_p95 is seconds. Edge fault styling
// in buildScene uses the same 5% error threshold.
export const HEAT_THRESHOLDS:Record<string,{warn:number;critical:number}>={error_ratio:{warn:.01,critical:.05},latency_p95:{warn:.3,critical:1}};
export function heatLevel(key:string,metric?:MetricValue):HeatLevel{
  if(!metric||metric.quality==='unavailable'||metric.value==null||!Number.isFinite(metric.value))return 'none';
  const limits=HEAT_THRESHOLDS[key];
  if(!limits)return 'ok';
  return metric.value>=limits.critical?'critical':metric.value>=limits.warn?'warn':'ok';
}
export type HealthFilter='all'|'critical'|'degraded'|'unknown'|'online';
export function matchesHealth(node:CloudNode,filter:HealthFilter){
  return filter==='all'||(filter==='critical'?node.health==='critical'||node.health==='offline':node.health===filter);
}
export function healthCounts(nodes:CloudNode[]){
  return {
    online:nodes.filter(n=>n.health==='online').length,
    degraded:nodes.filter(n=>n.health==='degraded').length,
    critical:nodes.filter(n=>n.health==='critical'||n.health==='offline').length,
    unknown:nodes.filter(n=>n.health==='unknown').length,
  };
}
export function ingressRate(nodes:CloudNode[]){
  const gateways=nodes.filter(n=>serviceTier(n)==='gateway');
  const metrics=gateways.map(n=>n.metrics.requests).filter((m):m is MetricValue=>!!m&&m.value!=null&&Number.isFinite(m.value)&&(m.quality==='full'||m.quality==='sampled'));
  return {gateways:gateways.length,reporting:metrics.length,value:metrics.length?metrics.reduce((sum,m)=>sum+m.value!,0):null,sampled:metrics.some(m=>m.quality==='sampled')};
}

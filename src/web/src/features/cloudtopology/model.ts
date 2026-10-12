import dagre from '@dagrejs/dagre';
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
export const trafficLevel=(value:number|null)=>value==null||value<=0?1:value<10?2:value<100?3:value<1000?4:5;
export type ServiceFlowNode=Node<{node:CloudNode;pulse:boolean;dimmed?:boolean;impact?:'observed'|'potential'},'service'>;
export type ServiceFlowEdge=Edge<{edge:CloudEdge}>;
export function connectedIds(snapshot:CloudSnapshotResponse,id:string){const result=new Set([id]);snapshot.edges.forEach(e=>{if(e.source===id)result.add(e.target);if(e.target===id)result.add(e.source);});return result;}

export function buildScene(snapshot:CloudSnapshotResponse,positions?:Map<string,{x:number;y:number}>){
  const graph=new dagre.graphlib.Graph({multigraph:true}).setGraph({rankdir:'LR',ranksep:110,nodesep:45,marginx:20,marginy:20}).setDefaultEdgeLabel(()=>({}));
  if(!positions){
    const edgeEndpoints = new Set<string>();
    snapshot.edges.forEach(e => {
      edgeEndpoints.add(e.source);
      edgeEndpoints.add(e.target);
    });

    const connectedNodes = snapshot.nodes.filter(n => edgeEndpoints.has(n.id));
    const isolatedNodes = snapshot.nodes.filter(n => !edgeEndpoints.has(n.id)).sort((a,b)=>a.id.localeCompare(b.id));

    if (connectedNodes.length > 0) {
      [...connectedNodes].sort((a,b)=>a.id.localeCompare(b.id)).forEach(n=>graph.setNode(n.id,{width:220,height:108}));
      [...snapshot.edges].sort((a,b)=>a.id.localeCompare(b.id)).forEach(e=>graph.setEdge(e.source,e.target,{},e.id));
      dagre.layout(graph);

      if (isolatedNodes.length > 0) {
        let maxY = 0;
        let minX = Infinity;
        connectedNodes.forEach(n => {
          const pt = graph.node(n.id);
          if (pt) {
            if (pt.y > maxY) maxY = pt.y;
            if (pt.x < minX) minX = pt.x;
          }
        });
        if (minX === Infinity) minX = 110;
        const startY = maxY + 130;
        const cols = Math.min(3, Math.max(2, isolatedNodes.length));
        const gapX = 250;
        const gapY = 130;

        isolatedNodes.forEach((n, i) => {
          const col = i % cols;
          const row = Math.floor(i / cols);
          graph.setNode(n.id, {
            width: 220,
            height: 108,
            x: minX + col * gapX,
            y: startY + row * gapY
          });
        });
      }
    } else {
      [...snapshot.nodes].sort((a,b)=>a.id.localeCompare(b.id)).forEach(n=>graph.setNode(n.id,{width:220,height:108}));
      [...snapshot.edges].sort((a,b)=>a.id.localeCompare(b.id)).forEach(e=>graph.setEdge(e.source,e.target,{},e.id));
      dagre.layout(graph);
    }
  }
  const nodes:ServiceFlowNode[]=snapshot.nodes.map(node=>{
    const at=node.health_observed_at?Date.parse(node.health_observed_at):0;
    const pulse=['critical','offline','degraded'].includes(node.health)&&at>0&&Date.now()-at<=60000&&Date.now()>=at;
    const point=positions?null:graph.node(node.id);
    return {id:node.id,type:'service',position:positions?.get(node.id)??{x:(point?.x??110)-110,y:(point?.y??54)-54},data:{node,pulse},ariaLabel:node.display_name+' · '+healthLabel[node.health],width:220,height:108};
  });
  const edges:ServiceFlowEdge[]=snapshot.edges.map(edge=>{
    const rate=edge.metrics.requests?.value??null;
    const faulty=edge.freshness==='fresh'&&(edge.metrics.error_ratio?.value??0)>.05;
    const color=faulty?healthColor.critical:edge.provenance==='observed'&&edge.freshness==='fresh'?'#648eaa':'#607080';
    const dash=edge.freshness==='stale'?'3 7':edge.relation==='redundant_with'?'8 4 2 4':edge.provenance==='configured'||edge.relation==='runs_on'?'6 5':undefined;
    return {id:edge.id,source:edge.source,target:edge.target,data:{edge},type:'smoothstep',animated:edge.provenance==='observed'&&edge.freshness==='fresh'&&rate!==null&&rate>0,markerEnd:{type:MarkerType.ArrowClosed,color,width:14,height:14},style:{stroke:color,strokeWidth:trafficLevel(rate),strokeDasharray:dash},label:edge.provenance==='observed'?formatMetric(edge.metrics.requests):edge.relation,labelStyle:{fill:'#8996a5',fontSize:10},labelBgStyle:{fill:'var(--token-surface)',fillOpacity:.94},labelBgPadding:[5,3] as [number,number],labelBgBorderRadius:3,ariaLabel:edge.relation+' · '+edge.provider};
  });
  return {nodes,edges,topologyRevision:snapshot.topology_revision};
}

import {useEffect,useRef,useState,useMemo} from 'react';
import {ReactFlow,Background,Controls,Panel,ViewportPortal,applyNodeChanges} from '@xyflow/react';
import type {ReactFlowInstance} from '@xyflow/react';
import {Maximize2,X} from 'lucide-react';
import '@xyflow/react/dist/style.css';
import type {CloudSnapshotResponse,CloudImpact} from './types';
import {buildScene,connectedIds,tierLabel} from './model';
import type {ServiceFlowNode,ServiceFlowEdge} from './model';
import {ServiceNode} from './ServiceNode';
export interface ServiceTopologyMapProps {snapshot:CloudSnapshotResponse;selectedId:string|null;selectedEdgeId:string|null;impact:CloudImpact|null;visibleIds?:Set<string>;onSelectNode:(id:string)=>void;onSelectEdge:(id:string)=>void;onClear:()=>void}
const nodeTypes={service:ServiceNode};
export function ServiceTopologyMap({snapshot,selectedId,selectedEdgeId,impact,visibleIds,onSelectNode,onSelectEdge,onClear}:ServiceTopologyMapProps){
  const scene=useMemo(()=>buildScene(snapshot),[snapshot.topology_revision]);
  const [nodes,setNodes]=useState<ServiceFlowNode[]>(scene.nodes);
  const flow=useRef<ReactFlowInstance<ServiceFlowNode,ServiceFlowEdge>|null>(null);
  const [edges,setEdges]=useState<ServiceFlowEdge[]>(scene.edges);
  useEffect(()=>{
    const latest=buildScene(snapshot,new Map(scene.nodes.map(n=>[n.id,n.position])));const connected=selectedId?connectedIds(snapshot,selectedId):null;
    setNodes(previous=>latest.nodes.map(n=>{
      const existing=previous.find(p=>p.id===n.id);
      // Keep measured geometry with dragged positions; losing it briefly removes
      // React Flow's edge SVGs and the drawer's focus origin on every selection.
      return {...n,position:existing?.position??n.position,measured:existing?.measured??n.measured,selected:n.id===selectedId,hidden:!!visibleIds&&!visibleIds.has(n.id),data:{...n.data,dimmed:!!connected&&!connected.has(n.id),impact:impact?.confirmed_candidates.includes(n.id)?'observed':impact?.potential_dependencies.includes(n.id)?'potential':undefined}};
    }));
    setEdges(latest.edges.map(e=>({...e,selected:e.id===selectedEdgeId,hidden:!!visibleIds&&(!visibleIds.has(e.source)||!visibleIds.has(e.target)),style:{...e.style,opacity:selectedId&&e.source!==selectedId&&e.target!==selectedId? .18:1}})));
  },[snapshot,scene,selectedId,selectedEdgeId,impact,visibleIds]);
  const fit=()=>void flow.current?.fitView({padding:.2,duration:250});
  const select=(id:string)=>{onSelectNode(id);requestAnimationFrame(()=>void flow.current?.fitView({nodes:[{id}],padding:1.2,duration:250,maxZoom:1.15}));};
  return <div className="cloud-workspace" onKeyDown={e=>{if(e.key==='Escape'&&(selectedId||selectedEdgeId)){e.stopPropagation();onClear();}}}>
    <div className="cloud-graph">
      <ReactFlow<ServiceFlowNode,ServiceFlowEdge> nodes={nodes} edges={edges} nodeTypes={nodeTypes} onInit={instance=>{flow.current=instance;}} onNodesChange={changes=>setNodes(prev=>applyNodeChanges(changes,prev))} onNodeClick={(_,n)=>select(n.id)} onEdgeClick={(event,e)=>{
        const target=event.currentTarget;
        if((target instanceof HTMLElement||target instanceof SVGElement)&&typeof target.focus==='function')target.focus();
        onSelectEdge(e.id);
      }} onPaneClick={onClear} nodesConnectable={false} edgesReconnectable={false} deleteKeyCode={null} fitView minZoom={.15} maxZoom={1.6} colorMode="dark" proOptions={{hideAttribution:true}}>
        <ViewportPortal>{scene.tiers.map(tier=><div key={tier.id} className="cloud-tier" style={{left:tier.x,top:tier.y,width:tier.width,height:tier.height}}><span>{tierLabel[tier.id]} <small>{tier.count}</small></span></div>)}</ViewportPortal>
        <Background color="#293744" gap={24} size={1}/><Controls showInteractive={false}/>
        <Panel position="top-right"><button type="button" onClick={fit} aria-label="Vừa khung"><Maximize2 size={14}/>Vừa khung</button>{selectedId&&<button type="button" onClick={onClear} aria-label="Bỏ chọn"><X size={14}/></button>}</Panel>
        <Panel position="bottom-center"><div className="cloud-legend"><span><i/>Quan sát</span><span><i className="configured"/>Khai báo</span><span><i className="stale"/>Dữ liệu cũ</span></div></Panel>
      </ReactFlow>
      {visibleIds?.size===0?<div className="cloud-graph-empty">Không có dịch vụ khớp bộ lọc.</div>:snapshot.nodes.length===0?<div className="cloud-graph-empty">Catalog chưa có dịch vụ trong scope này.</div>:null}
    </div>
  </div>;
}

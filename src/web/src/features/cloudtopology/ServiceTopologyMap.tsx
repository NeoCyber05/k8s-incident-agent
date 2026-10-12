import {useEffect,useRef,useState,useMemo} from 'react';
import {ReactFlow,Background,Controls,Panel,applyNodeChanges} from '@xyflow/react';
import type {ReactFlowInstance} from '@xyflow/react';
import {Maximize2,X} from 'lucide-react';
import '@xyflow/react/dist/style.css';
import type {CloudSnapshotResponse,CloudImpact} from './types';
import {buildScene,connectedIds} from './model';
import type {ServiceFlowNode,ServiceFlowEdge} from './model';
import {ServiceNode} from './ServiceNode';
import {TopologyDetails} from './TopologyDetails';
export interface ServiceTopologyMapProps {snapshot:CloudSnapshotResponse;selectedId:string|null;selectedEdgeId:string|null;impact:CloudImpact|null;visibleIds?:Set<string>;onSelectNode:(id:string)=>void;onSelectEdge:(id:string)=>void;onClear:()=>void}
const nodeTypes={service:ServiceNode};
export function ServiceTopologyMap({snapshot,selectedId,selectedEdgeId,impact,visibleIds,onSelectNode,onSelectEdge,onClear}:ServiceTopologyMapProps){
  const scene=useMemo(()=>buildScene(snapshot),[snapshot.topology_revision]);
  const [nodes,setNodes]=useState<ServiceFlowNode[]>(scene.nodes);
  const flow=useRef<ReactFlowInstance<ServiceFlowNode,ServiceFlowEdge>|null>(null);
  const frame=useRef<HTMLDivElement>(null);
  const [edges,setEdges]=useState<ServiceFlowEdge[]>(scene.edges);
  const selectedNode=snapshot.nodes.find(n=>n.id===selectedId)??null;const selectedEdge=snapshot.edges.find(e=>e.id===selectedEdgeId)??null;
  useEffect(()=>{
    const latest=buildScene(snapshot,new Map(scene.nodes.map(n=>[n.id,n.position])));const connected=selectedId?connectedIds(snapshot,selectedId):null;
    setNodes(previous=>latest.nodes.map(n=>({...n,position:previous.find(p=>p.id===n.id)?.position??n.position,selected:n.id===selectedId,hidden:!!visibleIds&&!visibleIds.has(n.id),data:{...n.data,dimmed:!!connected&&!connected.has(n.id),impact:impact?.confirmed_candidates.includes(n.id)?'observed':impact?.potential_dependencies.includes(n.id)?'potential':undefined}})));
    setEdges(latest.edges.map(e=>({...e,selected:e.id===selectedEdgeId,hidden:!!visibleIds&&(!visibleIds.has(e.source)||!visibleIds.has(e.target)),style:{...e.style,opacity:selectedId&&e.source!==selectedId&&e.target!==selectedId? .18:1}})));
  },[snapshot,scene,selectedId,selectedEdgeId,impact,visibleIds]);
  const fit=()=>void flow.current?.fitView({padding:.2,duration:250});
  const select=(id:string)=>{onSelectNode(id);requestAnimationFrame(()=>void flow.current?.fitView({nodes:[{id}],padding:1.2,duration:250,maxZoom:1.15}));};
  const close=()=>{const old=selectedId;onClear();requestAnimationFrame(()=>{if(old)Array.from(frame.current?.querySelectorAll<HTMLElement>('.react-flow__node')??[]).find(el=>el.getAttribute('data-id')===old)?.focus();});};
  return <div ref={frame} className="cloud-workspace" onKeyDown={e=>{if(e.key==='Escape'){e.stopPropagation();close();}}}>
    <div className="cloud-graph">
      <ReactFlow<ServiceFlowNode,ServiceFlowEdge> nodes={nodes} edges={edges} nodeTypes={nodeTypes} onInit={instance=>{flow.current=instance;}} onNodesChange={changes=>setNodes(prev=>applyNodeChanges(changes,prev))} onNodeClick={(_,n)=>select(n.id)} onEdgeClick={(_,e)=>onSelectEdge(e.id)} onPaneClick={onClear} nodesConnectable={false} edgesReconnectable={false} deleteKeyCode={null} fitView minZoom={.15} maxZoom={1.6} colorMode="dark" proOptions={{hideAttribution:true}}>
        <Background color="#293744" gap={24} size={1}/><Controls showInteractive={false}/>
        <Panel position="top-right"><button type="button" onClick={fit} aria-label="Vừa khung"><Maximize2 size={14}/>Vừa khung</button>{selectedId&&<button type="button" onClick={close} aria-label="Bỏ chọn"><X size={14}/></button>}</Panel>
        <Panel position="bottom-center"><div className="cloud-legend"><span><i/>Quan sát</span><span><i className="configured"/>Khai báo</span><span><i className="stale"/>Dữ liệu cũ</span></div></Panel>
      </ReactFlow>
      {visibleIds?.size===0?<div className="cloud-graph-empty">Không có dịch vụ khớp bộ lọc.</div>:snapshot.nodes.length===0?<div className="cloud-graph-empty">Catalog chưa có dịch vụ trong scope này.</div>:null}
    </div>
    {(selectedNode||selectedEdge)&&<TopologyDetails snapshot={snapshot} node={selectedNode} edge={selectedEdge} impact={impact} onClose={close}/>}
  </div>;
}

import type {ReactNode} from 'react';
import {ArrowRight} from 'lucide-react';
import type {CloudNode,CloudSnapshotResponse} from './types';
import {healthLabel} from './model';

const LIMIT=4;

export function neighbours(snapshot:CloudSnapshotResponse,nodeId:string){
  const byId=new Map(snapshot.nodes.map(n=>[n.id,n]));
  const up=new Set<string>(),down=new Set<string>();
  for(const e of snapshot.edges){
    if(e.target===nodeId&&e.source!==nodeId)up.add(e.source);
    if(e.source===nodeId&&e.target!==nodeId)down.add(e.target);
  }
  const pick=(ids:Set<string>)=>[...ids].map(id=>byId.get(id)).filter((n):n is CloudNode=>!!n).sort((a,b)=>a.display_name.localeCompare(b.display_name,'vi'));
  return {upstream:pick(up),downstream:pick(down)};
}

// Dependency strip inspired by versus-incident ServiceTopologyStrip (MIT); see ../../components/versus-incident.LICENSE.
// This view describes direct callers and dependencies without implying a DAG.
export function ServiceTopologyStrip({snapshot,node,renderService}:{snapshot:CloudSnapshotResponse;node:CloudNode;renderService:(id:string)=>ReactNode}){
  const {upstream,downstream}=neighbours(snapshot,node.id);
  const column=(label:string,items:CloudNode[])=> (
    <div className="cloud-strip-col">
      <span className="cloud-strip-label">{label}</span>
      {items.length?(
        <ul>
          {items.slice(0,LIMIT).map(n=><li key={n.id}><i data-health={n.health} title={healthLabel[n.health]}/>{renderService(n.id)}</li>)}
          {items.length>LIMIT&&<li className="cloud-strip-more">+{items.length-LIMIT} dịch vụ khác</li>}
        </ul>
      ):<p>Không có</p>}
    </div>
  );
  return (
    <nav className="cloud-strip" aria-label="Chuỗi phụ thuộc">
      {column('Upstream',upstream)}
      <ArrowRight size={14} aria-hidden/>
      <div className="cloud-strip-col cloud-strip-focus"><span className="cloud-strip-label">Đang xem</span><strong><i data-health={node.health}/>{node.display_name}</strong></div>
      <ArrowRight size={14} aria-hidden/>
      {column('Downstream',downstream)}
    </nav>
  );
}

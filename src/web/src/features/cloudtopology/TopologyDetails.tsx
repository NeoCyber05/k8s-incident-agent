import {useEffect,useRef,useState} from 'react';
import {Link,useSearchParams} from 'react-router-dom';
import {ArrowRight,ExternalLink} from 'lucide-react';
import {PeekPanel} from '../../components/PeekPanel';
import type {CloudSnapshotResponse,CloudNode,CloudEdge,CloudImpact} from './types';
import {formatMetric,healthLabel,metricLabel} from './model';
import {ServiceTopologyStrip} from './ServiceTopologyStrip';
interface Props {snapshot:CloudSnapshotResponse;node:CloudNode|null;edge:CloudEdge|null;impact:CloudImpact|null;onClose:()=>void}
const tabs=[{id:'health',label:'Sức khỏe'},{id:'dependencies',label:'Kết nối'},{id:'incidents',label:'Sự cố / RCA'}] as const;
type DetailTab=typeof tabs[number]['id'];
export function TopologyDetails({snapshot,node,edge,impact,onClose}:Props){
  const [searchParams]=useSearchParams();
  const tabRefs=useRef<(HTMLButtonElement|null)[]>([]);
  const [tab,setTab]=useState<DetailTab>('health');
  const selectionKey=(node?.id??'')+'|'+(edge?.id??'');
  useEffect(()=>{setTab('health');},[selectionKey]);
  const metrics=edge?.metrics??node?.metrics??{};
  const source=edge?snapshot.nodes.find(n=>n.id===edge.source):null;
  const target=edge?snapshot.nodes.find(n=>n.id===edge.target):null;
  const incoming=snapshot.edges.filter(e=>e.target===node?.id);
  const outgoing=snapshot.edges.filter(e=>e.source===node?.id);
  const serviceLink=(id:string)=>{
    const item=snapshot.nodes.find(n=>n.id===id);
    if(!item)return <span>Dịch vụ ngoài graph đang hiển thị</span>;
    const params=new URLSearchParams({application_id:snapshot.scope.application_id,environment:snapshot.scope.environment,namespace:snapshot.scope.namespace,service:item.service_name});
    for(const key of ['window','depth']){const value=searchParams.get(key);if(value)params.set(key,value);}
    return <Link to={'/cloud-topology?'+params}>{item.display_name}</Link>;
  };
  const dependencies=(edges:CloudEdge[],incoming:boolean)=>edges.length?edges.map(e=><div className="cloud-dependency" key={e.id}>
    <strong>{serviceLink(incoming?e.source:e.target)}</strong>
    <span>{e.relation} · {e.provenance==='configured'?'Khai báo':'Quan sát'} · {e.provider}{e.freshness==='stale'?' · Dữ liệu cũ':''}</span>
    {e.evidence_refs.map(ref=><code key={ref}>{ref}</code>)}
  </div>):<p>Chưa có liên kết trong graph đang hiển thị.</p>;
  const title=edge?<>{source?.display_name}<ArrowRight size={14} aria-hidden/>{target?.display_name}</>:node?.display_name;
  return <PeekPanel open title={title} eyebrow={edge?'Liên kết':'Dịch vụ'} ariaLabel="Chi tiết topology" onClose={onClose} focusKey={selectionKey} scrollKey={selectionKey+'|'+tab}>
    <div className="cloud-details">
      {node&&!edge&&<span className="cloud-health-label" data-health={node.health}>{healthLabel[node.health]}</span>}
      {(edge||tab==='health')&&<dl className="cloud-facts"><div><dt>Ứng dụng</dt><dd>{snapshot.scope.application_id}</dd></div><div><dt>Namespace</dt><dd>{snapshot.scope.namespace}</dd></div><div><dt>Nguồn</dt><dd>{edge?.provider??snapshot.scope.source_id}</dd></div><div><dt>Cửa sổ</dt><dd>{new Date(snapshot.window_start).toLocaleTimeString('vi-VN')} – {new Date(snapshot.window_end).toLocaleTimeString('vi-VN')}</dd></div>{edge&&<><div><dt>Quan hệ</dt><dd>{edge.relation}</dd></div><div><dt>Bằng chứng</dt><dd>{edge.provenance==='configured'?'Khai báo cấu hình':'Quan sát từ telemetry'} · {edge.freshness==='stale'?'Dữ liệu cũ':edge.freshness==='fresh'?'Mới':'Cấu hình'}</dd></div></>}</dl>}
      {node&&!edge&&<div className="cloud-detail-tabs" role="tablist" aria-label="Nội dung dịch vụ">{tabs.map((item,i)=><button key={item.id} ref={el=>{tabRefs.current[i]=el;}} id={'cloud-tab-'+item.id} type="button" role="tab" aria-selected={tab===item.id} tabIndex={tab===item.id?0:-1} aria-controls="cloud-detail-panel" onClick={()=>setTab(item.id)} onKeyDown={e=>{if(['ArrowRight','ArrowLeft','Home','End'].includes(e.key)){e.preventDefault();const next=e.key==='Home'?0:e.key==='End'?tabs.length-1:(i+(e.key==='ArrowRight'?1:tabs.length-1))%tabs.length;setTab(tabs[next].id);tabRefs.current[next]?.focus();}}}>{item.label}{item.id==='incidents'&&node.incidents.length>0?<small>{node.incidents.length}</small>:null}</button>)}</div>}
      <div id="cloud-detail-panel" role={node&&!edge?'tabpanel':undefined} aria-labelledby={node&&!edge?'cloud-tab-'+tab:undefined}>
      {node&&!edge&&tab==='health'&&<ServiceTopologyStrip snapshot={snapshot} node={node} renderService={serviceLink}/>}
      {(edge||tab==='health')&&<>
      {node&&!edge&&node.reasons.map(reason=><p className="cloud-reason" key={reason}>{reason}</p>)}
      <h3>Chỉ số</h3><div className="cloud-detail-metrics">{Object.keys(metrics).length?Object.entries(metrics).map(([k,m])=><div key={k}><span>{metricLabel[k]??k}</span><strong>{formatMetric(m)}</strong><small>{m.source} · {m.quality}{m.observed_at?' · '+new Date(m.observed_at).toLocaleTimeString('vi-VN'):''}</small></div>):<p>Chưa có chỉ số gắn với dịch vụ này.</p>}</div>
      {node&&!edge&&!!node.field_refs.length&&<><h3>Hiện trường ITS</h3>{node.field_refs.map(f=><Link key={f.node_id} className="cloud-field-link" to={'/map?'+new URLSearchParams({node:f.node_id})}><ExternalLink size={12}/>Xem {f.node_id} trên bản đồ ITS <small>{f.relation}</small></Link>)}</>}
      </>}
      {edge&&<><h3>Tham chiếu</h3>{edge.evidence_refs.map(ref=><code className="cloud-evidence" key={ref}>{ref}</code>)}<p className="cloud-reason">Quan hệ kết nối hỗ trợ điều tra; không tự xác nhận nguyên nhân gốc.</p></>}
      {node&&!edge&&tab==='dependencies'&&<><h3>Kết nối vào / Upstream</h3>{dependencies(incoming,true)}<h3>Kết nối ra / Downstream</h3>{dependencies(outgoing,false)}<p>Graph có thể chỉ chứa một phần kết nối. Cạnh khai báo và dữ liệu cũ không xác nhận luồng gọi đang hoạt động.</p>
      {impact&&<><h3>Phạm vi ảnh hưởng</h3><p className="cloud-reason">Tính theo chiều ngược luồng gọi, sâu {impact.depth} tầng.{impact.incomplete?' Dữ liệu chưa đầy đủ.':''}</p><strong className="cloud-detail-caption">Có thể bị ảnh hưởng · quan sát</strong>{impact.confirmed_candidates.length?impact.confirmed_candidates.map(id=><p key={id}>{serviceLink(id)}</p>):<p>Chưa có cạnh truyền lỗi hợp lệ.</p>}<strong className="cloud-detail-caption">Phụ thuộc tiềm năng · khai báo</strong>{impact.potential_dependencies.length?impact.potential_dependencies.map(id=><p key={id}>{serviceLink(id)}</p>):<p>Không có phụ thuộc khai báo phù hợp.</p>}</>}</>}
      {node&&!edge&&tab==='incidents'&&<><h3>Sự cố / RCA</h3>{node.incidents.length?node.incidents.map(i=><div className="cloud-incident" key={i.incident_id}><Link to={'/incidents/'+encodeURIComponent(i.incident_id)}>{i.title}</Link><small>{i.status} · {i.severity==='unknown'?'Không có cảnh báo đang hoạt động':i.severity}</small>{i.rca_run_id?<span>RCA run · {i.rca_run_id}</span>:<span>Chưa có báo cáo RCA</span>}</div>):<p>Không có sự cố liên quan trong scope.</p>}</>}
      </div>
    </div>
  </PeekPanel>;
}

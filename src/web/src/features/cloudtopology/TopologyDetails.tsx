import {useEffect,useRef} from 'react';
import {Link} from 'react-router-dom';
import {X,ArrowRight,ExternalLink} from 'lucide-react';
import type {CloudSnapshotResponse,CloudNode,CloudEdge,CloudImpact} from './types';
import {formatMetric,healthLabel,metricLabel} from './model';
interface Props {snapshot:CloudSnapshotResponse;node:CloudNode|null;edge:CloudEdge|null;impact:CloudImpact|null;onClose:()=>void}
export function TopologyDetails({snapshot,node,edge,impact,onClose}:Props){
  const closeRef=useRef<HTMLButtonElement>(null);
  useEffect(()=>{closeRef.current?.focus();},[node?.id,edge?.id]);
  const metrics=edge?.metrics??node?.metrics??{};
  const source=edge?snapshot.nodes.find(n=>n.id===edge.source):null;
  const target=edge?snapshot.nodes.find(n=>n.id===edge.target):null;
  return <aside className="cloud-details" aria-label="Chi tiết topology" onKeyDown={e=>{if(e.key==='Escape'){e.stopPropagation();onClose();}}}>
    <div className="cloud-details-head"><span>{edge?'Liên kết':'Dịch vụ'}</span><button ref={closeRef} type="button" aria-label="Đóng chi tiết" onClick={onClose}><X size={16}/></button></div>
    <div className="cloud-details-content">
      <h2>{edge?<>{source?.display_name}<ArrowRight size={14}/>{target?.display_name}</>:node?.display_name}</h2>
      {node&&!edge&&<span className="cloud-health-label" data-health={node.health}>{healthLabel[node.health]}</span>}
      <dl className="cloud-facts"><div><dt>Ứng dụng</dt><dd>{snapshot.scope.application_id}</dd></div><div><dt>Namespace</dt><dd>{snapshot.scope.namespace}</dd></div><div><dt>Nguồn</dt><dd>{edge?.provider??snapshot.scope.source_id}</dd></div><div><dt>Cửa sổ</dt><dd>{new Date(snapshot.window_start).toLocaleTimeString('vi-VN')} – {new Date(snapshot.window_end).toLocaleTimeString('vi-VN')}</dd></div>{edge&&<><div><dt>Quan hệ</dt><dd>{edge.relation}</dd></div><div><dt>Bằng chứng</dt><dd>{edge.provenance==='configured'?'Khai báo cấu hình':'Quan sát từ telemetry'} · {edge.freshness==='stale'?'Dữ liệu cũ':edge.freshness==='fresh'?'Mới':'Cấu hình'}</dd></div></>}</dl>
      {node&&!edge&&node.reasons.map(reason=><p className="cloud-reason" key={reason}>{reason}</p>)}
      <h3>Chỉ số</h3><div className="cloud-detail-metrics">{Object.keys(metrics).length?Object.entries(metrics).map(([k,m])=><div key={k}><span>{metricLabel[k]??k}</span><strong>{formatMetric(m)}</strong><small>{m.source} · {m.quality}{m.observed_at?' · '+new Date(m.observed_at).toLocaleTimeString('vi-VN'):''}</small></div>):<p>Chưa có chỉ số gắn với dịch vụ này.</p>}</div>
      {edge&&<><h3>Tham chiếu</h3>{edge.evidence_refs.map(ref=><code className="cloud-evidence" key={ref}>{ref}</code>)}<p className="cloud-reason">Quan hệ kết nối hỗ trợ điều tra; không tự xác nhận nguyên nhân gốc.</p></>}
      {node&&!edge&&impact&&<><h3>Phạm vi ảnh hưởng</h3><p className="cloud-reason">Tính theo chiều ngược luồng gọi, sâu {impact.depth} tầng.{impact.incomplete?' Dữ liệu chưa đầy đủ.':''}</p><strong className="cloud-detail-caption">Có thể bị ảnh hưởng · quan sát</strong>{impact.confirmed_candidates.length?impact.confirmed_candidates.map(id=><p key={id}>{snapshot.nodes.find(n=>n.id===id)?.display_name??'Dịch vụ ngoài phần graph đang hiển thị'}</p>):<p>Chưa có cạnh truyền lỗi hợp lệ.</p>}<strong className="cloud-detail-caption">Phụ thuộc tiềm năng · khai báo</strong>{impact.potential_dependencies.length?impact.potential_dependencies.map(id=><p key={id}>{snapshot.nodes.find(n=>n.id===id)?.display_name??'Dịch vụ ngoài phần graph đang hiển thị'}</p>):<p>Không có phụ thuộc khai báo phù hợp.</p>}</>}
      {node&&!edge&&<><h3>Sự cố / RCA</h3>{node.incidents.length?node.incidents.map(i=><div className="cloud-incident" key={i.incident_id}><Link to={'/incidents/'+encodeURIComponent(i.incident_id)}>{i.title}</Link><small>{i.status} · {i.severity==='unknown'?'Không có cảnh báo đang hoạt động':i.severity}</small>{i.rca_run_id?<span>RCA run · {i.rca_run_id}</span>:<span>Chưa có báo cáo RCA</span>}</div>):<p>Không có sự cố liên quan trong scope.</p>}
      {!!node.field_refs.length&&<><h3>Hiện trường ITS</h3>{node.field_refs.map(f=><Link key={f.node_id} className="cloud-field-link" to={'/map?'+new URLSearchParams({node:f.node_id})}><ExternalLink size={12}/>Xem {f.node_id} trên bản đồ ITS <small>{f.relation}</small></Link>)}</>}</>}
    </div>
  </aside>;
}

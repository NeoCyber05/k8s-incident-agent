import {useEffect,useState} from 'react';
import {useSearchParams} from 'react-router-dom';
import {useQuery} from '@tanstack/react-query';
import {RefreshCw,Search,Network,List,LayoutGrid,Table as TableIcon,CheckCircle2,AlertTriangle,AlertOctagon,HelpCircle,Server,Database,Cpu,Radio,Layers,ChevronRight} from 'lucide-react';
import {fetchCloudScopes,fetchCloudTopology} from './api';
import {scopeKey,sameScope} from './types';
import type {CloudWindow} from './types';
import {ServiceTopologyMap} from './ServiceTopologyMap';
import {formatMetric,healthLabel} from './model';
import {TopologyDetails} from './TopologyDetails';
import './cloudtopology.css';

const HIDDEN_APPS = new Set(['astronomy-shop', 'flight-ticket', 'flower', 'tidb-with-operator', 'train-ticket']);

export function CloudTopologyPage(){
  const [params,setParams]=useSearchParams();
  const [search,setSearch]=useState('');
  const [health,setHealth]=useState('all');
  const [listOpen,setListOpen]=useState(false);
  const [edgeId,setEdgeId]=useState<string|null>(null);
  const [viewMode,setViewMode]=useState<'graph'|'table'>('graph');

  const scopes=useQuery({queryKey:['cloud-scopes'],queryFn:({signal})=>fetchCloudScopes({signal}),staleTime:60000});
  const options=scopes.data??[];

  // Lọc chỉ hiển thị các ứng dụng trọng tâm (Hotel Reservation, Social Network, Local Services)
  const allApps=[...new Map(options.map(s=>[s.application_id,s])).values()];
  const apps=allApps.filter(s=>!HIDDEN_APPS.has(s.application_id));

  const app=params.get('application_id')??(apps.find(s=>s.application_id==='hotel-reservation')?.application_id??apps.find(s=>s.application_id==='aiops-its-local')?.application_id??apps[0]?.application_id);
  const appScopes=options.filter(s=>s.application_id===app);
  const env=params.get('environment')??appScopes[0]?.environment;
  const environments=[...new Set(appScopes.map(s=>s.environment))];
  const ns=params.get('namespace')??appScopes.find(s=>s.environment===env)?.namespace;
  const scope=appScopes.find(s=>s.environment===env&&s.namespace===ns);
  const requestedWindow=params.get('window');
  const window:CloudWindow=requestedWindow==='1m'||requestedWindow==='15m'?requestedWindow:'5m';
  const focus=params.get('service')??undefined;
  const depth=Math.min(5,Math.max(1,Number(params.get('depth'))||1));

  const query=useQuery({
    queryKey:['cloud-topology',scope?scopeKey(scope):'invalid',window,focus,depth],
    enabled:!!scope,
    queryFn:({signal})=>fetchCloudTopology(scope!,window,focus,depth,signal),
    refetchInterval:15000,
    placeholderData:previous=>previous&&scope&&sameScope(previous.scope,scope)?previous:undefined
  });

  const snapshot=query.data&&scope&&sameScope(query.data.scope,scope)?query.data:undefined;
  const selectedId=snapshot?.nodes.find(n=>n.service_name===focus)?.id??null;
  const selectedNode=snapshot?.nodes.find(n=>n.id===selectedId)??null;
  const selectedEdge=snapshot?.edges.find(e=>e.id===edgeId)??null;

  const update=(values:Record<string,string|undefined>)=>{
    const next=new URLSearchParams(params);
    Object.entries(values).forEach(([k,v])=>v?next.set(k,v):next.delete(k));
    setParams(next,{replace:true});
  };

  const changeScope=(values:Record<string,string|undefined>)=>{
    setEdgeId(null);
    setSearch('');
    setHealth('all');
    update({...values,service:undefined,depth:undefined});
  };

  useEffect(()=>{setEdgeId(null);},[scope&&scopeKey(scope)]);

  const partial=snapshot?.sources.some(s=>s.state!=='available');
  const stale=snapshot&&((Date.now()-Date.parse(snapshot.generated_at)>60000)||snapshot.sources.some(s=>s.state==='stale'));
  const filtered=snapshot?.nodes.filter(n=>(health==='all'||n.health===health)&&(n.service_name+' '+n.display_name).toLocaleLowerCase().includes(search.toLocaleLowerCase()))??[];

  const healthyCount=snapshot?.nodes.filter(n=>n.health==='online').length??0;
  const degradedCount=snapshot?.nodes.filter(n=>n.health==='degraded').length??0;
  const criticalCount=snapshot?.nodes.filter(n=>n.health==='critical'||n.health==='offline').length??0;

  const closeDetails=()=>{
    setEdgeId(null);
    update({service:undefined});
  };

  return (
    <section className="cloud-page" aria-label="Topology dịch vụ cloud">
      {/* KPI Summary Strip */}
      <div className="cloud-kpi-strip">
        <div className="cloud-kpi-card">
          <span className="cloud-kpi-label">Tổng dịch vụ</span>
          <span className="cloud-kpi-val">{snapshot?.coverage.total_nodes??'—'}</span>
        </div>
        <div className="cloud-kpi-card" data-tone="healthy">
          <span className="cloud-kpi-label">Hoạt động tốt</span>
          <span className="cloud-kpi-val"><CheckCircle2 size={14}/> {healthyCount}</span>
        </div>
        <div className="cloud-kpi-card" data-tone={degradedCount>0?'warning':'neutral'}>
          <span className="cloud-kpi-label">Suy giảm</span>
          <span className="cloud-kpi-val"><AlertTriangle size={14}/> {degradedCount}</span>
        </div>
        <div className="cloud-kpi-card" data-tone={criticalCount>0?'critical':'neutral'}>
          <span className="cloud-kpi-label">Lỗi nghiêm trọng</span>
          <span className="cloud-kpi-val"><AlertOctagon size={14}/> {criticalCount}</span>
        </div>
        <div className="cloud-kpi-card">
          <span className="cloud-kpi-label">Liên kết quan sát</span>
          <span className="cloud-kpi-val">{snapshot?.coverage.observed_edges??0} <small>/ {snapshot?.coverage.total_edges??0}</small></span>
        </div>
      </div>

      {/* Main Toolbar */}
      <div className="cloud-toolbar">
        <label>Ứng dụng
          <select aria-label="Ứng dụng" value={app??''} onChange={e=>changeScope({application_id:e.target.value,environment:undefined,namespace:undefined})}>
            {apps.map(s=><option key={s.application_id} value={s.application_id}>{s.display_name}</option>)}
          </select>
        </label>
        <label>Môi trường
          <select aria-label="Môi trường" value={env??''} onChange={e=>changeScope({environment:e.target.value,namespace:undefined})}>
            {environments.map(v=><option key={v}>{v}</option>)}
          </select>
        </label>
        <label>Namespace
          <select aria-label="Namespace" value={ns??''} onChange={e=>changeScope({namespace:e.target.value})}>
            {appScopes.filter(s=>s.environment===env).map(s=><option key={s.namespace}>{s.namespace}</option>)}
          </select>
        </label>
        <label>Cửa sổ
          <select aria-label="Cửa sổ dữ liệu" value={window} onChange={e=>update({window:e.target.value})}>
            <option value="1m">1 phút</option>
            <option value="5m">5 phút</option>
            <option value="15m">15 phút</option>
          </select>
        </label>
        <button className="cloud-refresh" type="button" aria-label="Làm mới topology" disabled={query.isFetching} onClick={()=>void query.refetch()}>
          <RefreshCw size={15} className={query.isFetching?'cloud-spin':''}/>
        </button>

        <div className="cloud-view-toggle" role="group" aria-label="Chế độ hiển thị">
          <button type="button" className={viewMode==='graph'?'active':''} onClick={()=>setViewMode('graph')} title="Sơ đồ Topology">
            <LayoutGrid size={14}/> Sơ đồ
          </button>
          <button type="button" className={viewMode==='table'?'active':''} onClick={()=>setViewMode('table')} title="Bảng dịch vụ">
            <TableIcon size={14}/> Danh mục
          </button>
        </div>
      </div>

      <div className="cloud-statusline">
        <span><Network size={13}/> {snapshot?.coverage.total_nodes??'—'} dịch vụ <b>·</b> {snapshot?.coverage.observed_edges??'—'} liên kết quan sát <b>·</b> {snapshot?.coverage.configured_edges??'—'} khai báo</span>
        <span>{snapshot?new Date(snapshot.generated_at).toLocaleTimeString('vi-VN'):''} · cập nhật 15s</span>
      </div>

      {scopes.isError && <div role="alert" className="cloud-message">Không tải được danh sách scope. <button onClick={()=>void scopes.refetch()}>Thử lại</button></div>}
      {scopes.isPending && <div role="status" className="cloud-message">Đang tải các ứng dụng…</div>}
      {!scope && <div role="alert" className="cloud-message">Không tìm thấy scope trong liên kết. <button onClick={()=>update({application_id:undefined,environment:undefined,namespace:undefined,service:undefined})}>Mở scope mặc định</button></div>}
      {query.isError && <div role="alert" className="cloud-message">{query.error.message} <button onClick={()=>void query.refetch()}>Thử lại</button>{focus&&<button onClick={()=>update({service:undefined})}>Bỏ chọn dịch vụ</button>}</div>}
      {partial && (
        <div className="cloud-notice">
          {stale?'Đang hiển thị bằng chứng cũ.':'Một số nguồn chưa có dữ liệu mới.'} {snapshot?.truncated?'Graph đã được giới hạn; phạm vi ảnh hưởng có thể thiếu.':''}
          <details>
            <summary>Nguồn dữ liệu</summary>
            {snapshot?.sources.map(s=><p key={s.provider}><strong>{s.provider}</strong> · {s.state}{s.reason?' — '+s.reason:''}{s.observed_at?' · '+new Date(s.observed_at).toLocaleTimeString('vi-VN'):''}</p>)}
          </details>
        </div>
      )}

      {snapshot && (
        <div className="cloud-tools">
          <label className="cloud-search">
            <Search size={15}/>
            <input aria-label="Tìm dịch vụ" placeholder="Tìm dịch vụ…" value={search} onChange={e=>setSearch(e.target.value)}/>
          </label>
          <select aria-label="Lọc trạng thái dịch vụ" value={health} onChange={e=>setHealth(e.target.value)}>
            <option value="all">Mọi trạng thái</option>
            <option value="critical">Lỗi nghiêm trọng</option>
            <option value="degraded">Suy giảm</option>
            <option value="offline">Mất kết nối</option>
            <option value="unknown">Chưa rõ</option>
            <option value="online">Hoạt động</option>
          </select>
          <button type="button" aria-expanded={listOpen} onClick={()=>setListOpen(v=>!v)}>
            <List size={15}/>Danh sách
          </button>
          {selectedId && (
            <label className="cloud-depth">Ảnh hưởng
              <select aria-label="Độ sâu ảnh hưởng" value={depth} onChange={e=>update({depth:e.target.value})}>
                {[1,2,3,4,5].map(n=><option key={n} value={n}>{n} tầng</option>)}
              </select>
            </label>
          )}
        </div>
      )}

      {listOpen && snapshot && (
        <div className="cloud-service-list" aria-label="Danh sách dịch vụ">
          {filtered.length ? filtered.map(n=>(
            <button key={n.id} type="button" aria-pressed={selectedId===n.id} onClick={()=>{setEdgeId(null);update({service:n.service_name});}}>
              <i data-health={n.health}/>
              <strong>{n.display_name}</strong>
              <small>{n.health}</small>
            </button>
          )) : <p>Không có dịch vụ khớp bộ lọc.</p>}
        </div>
      )}

      {query.isPending && scope && !snapshot && <div className="cloud-empty" role="status">Đang thu thập topology…</div>}

      {/* Main View Area: Graph or Table */}
      {snapshot && viewMode==='graph' && (
        <ServiceTopologyMap
          key={scopeKey(snapshot.scope)}
          snapshot={snapshot}
          selectedId={selectedId}
          selectedEdgeId={edgeId}
          impact={snapshot.impact?.focus===selectedId?snapshot.impact:null}
          visibleIds={new Set(filtered.map(n=>n.id))}
          onSelectNode={id=>{setEdgeId(null);update({service:snapshot.nodes.find(n=>n.id===id)?.service_name});}}
          onSelectEdge={id=>setEdgeId(id)}
          onClear={()=>{setEdgeId(null);update({service:undefined});}}
        />
      )}

      {snapshot && viewMode==='table' && (
        <div className="cloud-workspace cloud-table-workspace">
          <div className="cloud-table-container">
            <table className="cloud-table" aria-label="Bảng danh mục dịch vụ">
              <thead>
                <tr>
                  <th>Dịch vụ</th>
                  <th>Loại</th>
                  <th>Trạng thái</th>
                  <th>Lưu lượng (RPS)</th>
                  <th>Tỷ lệ lỗi</th>
                  <th>P95 Latency</th>
                  <th aria-label="Thao tác"></th>
                </tr>
              </thead>
              <tbody>
                {filtered.length ? filtered.map(n=>{
                  const Icon = n.kind==='database'?Database:n.kind==='worker'?Cpu:n.kind==='collector'||n.kind==='field_gateway'?Radio:n.kind==='reverse_proxy'?Network:n.kind==='telemetry'?Layers:Server;
                  const isSelected = selectedId===n.id;
                  const StatusIcon = n.health==='online'?CheckCircle2:n.health==='degraded'?AlertTriangle:(n.health==='critical'||n.health==='offline')?AlertOctagon:HelpCircle;
                  return (
                    <tr key={n.id} className={isSelected?'selected':''} onClick={()=>{setEdgeId(null);update({service:n.service_name});}}>
                      <td className="cloud-table-cell-name">
                        <span className="cloud-node-icon"><Icon size={14}/></span>
                        <div>
                          <strong>{n.display_name}</strong>
                          <small>{n.service_name}</small>
                        </div>
                      </td>
                      <td><span className="cloud-kind-tag">{n.kind}</span></td>
                      <td>
                        <span className="cloud-table-pill" data-health={n.health}>
                          <StatusIcon size={12}/>
                          <span>{healthLabel[n.health]}</span>
                        </span>
                      </td>
                      <td><b>{formatMetric(n.metrics.requests ?? n.metrics.job_throughput)}</b></td>
                      <td><b className={(n.metrics.error_ratio?.value??0)>0.05?'cloud-txt-error':''}>{formatMetric(n.metrics.error_ratio)}</b></td>
                      <td><b>{formatMetric(n.metrics.latency_p95 ?? n.metrics.queue_latency)}</b></td>
                      <td>
                        <button type="button" className="cloud-table-view-btn" title="Xem chi tiết" onClick={e=>{e.stopPropagation();setEdgeId(null);update({service:n.service_name});}}>
                          Chi tiết <ChevronRight size={13}/>
                        </button>
                      </td>
                    </tr>
                  );
                }) : (
                  <tr>
                    <td colSpan={7} className="cloud-table-empty">Không có dịch vụ nào khớp bộ lọc.</td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
          {(selectedNode||selectedEdge) && (
            <TopologyDetails snapshot={snapshot} node={selectedNode} edge={selectedEdge} impact={snapshot.impact?.focus===selectedId?snapshot.impact:null} onClose={closeDetails}/>
          )}
        </div>
      )}
    </section>
  );
}

import {useEffect,useState} from 'react';
import {useSearchParams} from 'react-router-dom';
import {useQuery} from '@tanstack/react-query';
import {RefreshCw,Network,LayoutGrid,Grid3x3,Table as TableIcon,CheckCircle2,AlertTriangle,AlertOctagon,HelpCircle,Gauge,Server,Database,Cpu,Radio,Layers,ChevronRight} from 'lucide-react';
import {KpiTile} from '../../components/KpiTile';
import {SegmentedControl} from '../../components/SegmentedControl';
import {SearchInput} from '../../components/SearchInput';
import {fetchCloudScopes,fetchCloudTopology} from './api';
import {scopeKey,sameScope} from './types';
import type {CloudWindow} from './types';
import {ServiceTopologyMap} from './ServiceTopologyMap';
import {ServiceHeatmap} from './ServiceHeatmap';
import {formatMetric,healthCounts,healthLabel,ingressRate,matchesHealth,sortServices} from './model';
import type {HealthFilter,ServiceSort} from './model';
import {TopologyDetails} from './TopologyDetails';
import {useRollingSeries} from './useRollingSeries';
import './cloudtopology.css';

type ViewMode='graph'|'heatmap'|'table';

export function CloudTopologyPage(){
  const [params,setParams]=useSearchParams();
  const [search,setSearch]=useState('');
  const [health,setHealth]=useState<HealthFilter>('all');
  const [edgeId,setEdgeId]=useState<string|null>(null);
  const [viewMode,setViewMode]=useState<ViewMode>('graph');
  const [sort,setSort]=useState<ServiceSort>('name');
  const [descending,setDescending]=useState(false);

  const scopes=useQuery({queryKey:['cloud-scopes'],queryFn:({signal})=>fetchCloudScopes({signal}),staleTime:60000});
  const options=(scopes.data??[]).filter(s=>s.capabilities.runtime!=='unavailable');
  const apps=[...new Map(options.map(s=>[s.application_id,s])).values()];
  const app=params.get('application_id')??(apps.find(s=>s.application_id==='hotel-reservation')?.application_id??apps.find(s=>s.application_id==='k8s-incident-agent-local')?.application_id??apps[0]?.application_id);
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
  const selectService=(serviceName?:string)=>{setEdgeId(null);update({service:serviceName});};

  useEffect(()=>{setEdgeId(null);setSearch('');setHealth('all');},[scope&&scopeKey(scope)]);

  const partial=snapshot?.sources.some(s=>s.state!=='available');
  const stale=snapshot&&((Date.now()-Date.parse(snapshot.generated_at)>60000)||snapshot.sources.some(s=>s.state==='stale'));
  const nodes=snapshot?.nodes??[];
  const filtered=nodes.filter(n=>matchesHealth(n,health)&&(n.service_name+' '+n.display_name).toLocaleLowerCase().includes(search.toLocaleLowerCase()));
  const counts=healthCounts(nodes);
  const ingress=ingressRate(nodes);
  const ingressText=ingress.value==null?'—':formatMetric({value:ingress.value,unit:'req/s',quality:ingress.sampled?'sampled':'full',source:'ingress',observed_at:null});
  const history=useRollingSeries(scope?scopeKey(scope):undefined,snapshot?.generated_at,snapshot?{online:counts.online,degraded:counts.degraded,critical:counts.critical,unknown:counts.unknown,rps:ingress.value}:null);
  const loading=!snapshot&&(scopes.isPending||(!!scope&&query.isPending));
  const total=nodes.length;
  const sorted=sortServices(filtered,sort,descending);
  const changeSort=(key:ServiceSort)=>{setSort(key);setDescending(sort===key?!descending:['requests','error_ratio','latency_p95'].includes(key));};
  const columns:{key:ServiceSort;label:string}[]=[{key:'name',label:'Dịch vụ'},{key:'health',label:'Trạng thái'},{key:'requests',label:'Lưu lượng (RPS)'},{key:'error_ratio',label:'Tỷ lệ lỗi'},{key:'latency_p95',label:'P95 Latency'}];
  const telemetryState=stale?'stale':partial?'partial':snapshot?'available':'unavailable';
  const telemetryText=stale?'Dữ liệu cũ':partial?'Chưa đầy đủ':snapshot?'Sẵn sàng':'Đang chờ';

  return (
    <section className="cloud-page" aria-label="Topology dịch vụ cloud" onKeyDown={event=>{
      // Search consumes Escape while clearing; native selects retain their own dismissal.
      if(event.key==='Escape'&&!event.defaultPrevented&&(selectedNode||selectedEdge)&&!(event.target instanceof HTMLSelectElement)){
        event.stopPropagation();
        // An explicit page Escape dismisses details and returns to the selection,
        // while context changes may intentionally keep a newer control focused.
        event.currentTarget.querySelector<HTMLButtonElement>('.ui-peek button[aria-label="Đóng chi tiết"]')?.focus();
        selectService(undefined);
      }
    }}>
      <header className="cloud-page-heading">
        <div><h1>Dịch vụ Cloud</h1><p>Kiến trúc dịch vụ, sức khỏe và bằng chứng kết nối</p></div>
        <div className="cloud-heading-actions">
          <span className="cloud-telemetry-state" data-state={telemetryState}><i/>Telemetry · {telemetryText}</span>
          {snapshot&&<span className="cloud-updated">Cập nhật {new Date(snapshot.generated_at).toLocaleTimeString('vi-VN')} · tự làm mới 15s</span>}
          <button className="cloud-refresh" type="button" aria-label="Làm mới topology" disabled={query.isFetching} onClick={()=>void query.refetch()}>
            <RefreshCw size={15} className={query.isFetching?'cloud-spin':''}/>
          </button>
        </div>
      </header>

      <div className="cloud-scope-bar">
        <select aria-label="Ứng dụng" value={app??''} onChange={e=>changeScope({application_id:e.target.value,environment:undefined,namespace:undefined})}>
          {apps.map(s=><option key={s.application_id} value={s.application_id}>{s.display_name}</option>)}
        </select>
        <span className="cloud-scope-sep" aria-hidden>/</span>
        <select aria-label="Môi trường" value={env??''} onChange={e=>changeScope({environment:e.target.value,namespace:undefined})}>
          {environments.map(v=><option key={v}>{v}</option>)}
        </select>
        <span className="cloud-scope-sep" aria-hidden>/</span>
        <select aria-label="Namespace" value={ns??''} onChange={e=>changeScope({namespace:e.target.value})}>
          {appScopes.filter(s=>s.environment===env).map(s=><option key={s.namespace}>{s.namespace}</option>)}
        </select>
        <SegmentedControl<CloudWindow> label="Cửa sổ dữ liệu" value={window} onChange={v=>update({window:v})} options={[{value:'1m',label:'1 phút'},{value:'5m',label:'5 phút'},{value:'15m',label:'15 phút'}]}/>
      </div>

      <div className="cloud-kpi-grid">
        <KpiTile label="Dịch vụ" icon={Network} loading={loading} value={snapshot?.coverage.total_nodes} foot={snapshot?`${snapshot.coverage.observed_edges} liên kết quan sát · ${snapshot.coverage.configured_edges} khai báo`:undefined}/>
        <KpiTile label="Hoạt động tốt" icon={CheckCircle2} tone="ok" loading={loading} value={snapshot?counts.online:undefined} foot={total?`${Math.round(counts.online/total*100)}% tổng số`:undefined} spark={history.online} sparkLabel="Số dịch vụ hoạt động qua các lần làm mới gần đây"/>
        <KpiTile label="Suy giảm" icon={AlertTriangle} tone={counts.degraded?'warn':undefined} loading={loading} value={snapshot?counts.degraded:undefined} spark={history.degraded} sparkLabel="Số dịch vụ suy giảm qua các lần làm mới gần đây"/>
        <KpiTile label="Lỗi nghiêm trọng" icon={AlertOctagon} tone={counts.critical?'critical':undefined} loading={loading} value={snapshot?counts.critical:undefined} foot="Gồm cả mất kết nối" spark={history.critical} sparkLabel="Số dịch vụ lỗi nghiêm trọng qua các lần làm mới gần đây"/>
        <KpiTile label="Chưa rõ sức khỏe" icon={HelpCircle} tone={counts.unknown?'info':undefined} loading={loading} value={snapshot?counts.unknown:undefined} foot="Thiếu telemetry để đánh giá"/>
        <KpiTile label="RPS tại ingress" icon={Gauge} loading={loading} value={snapshot?ingressText:undefined} foot={snapshot?`${ingress.reporting}/${ingress.gateways} gateway có dữ liệu`:undefined} spark={history.rps} sparkLabel="RPS tại ingress qua các lần làm mới gần đây"/>
      </div>

      {scopes.isError && <div role="alert" className="cloud-message">Không tải được danh sách scope. <button onClick={()=>void scopes.refetch()}>Thử lại</button></div>}
      {scopes.isPending && <div role="status" className="cloud-message">Đang tải các ứng dụng…</div>}
      {scopes.isSuccess && !scope && <div role="alert" className="cloud-message">{options.length?'Không tìm thấy scope trong liên kết.':'Chưa có ứng dụng trong catalog.'} <button onClick={()=>update({application_id:undefined,environment:undefined,namespace:undefined,service:undefined})}>Mở scope mặc định</button></div>}
      {query.isError && <div role="alert" className="cloud-message">{query.error.message} <button onClick={()=>void query.refetch()}>Thử lại</button>{focus&&<button onClick={()=>update({service:undefined})}>Bỏ chọn dịch vụ</button>}</div>}
      {(partial||stale||snapshot?.truncated) && (
        <div className="cloud-notice">
          {stale?'Đang hiển thị bằng chứng cũ.':'Một số nguồn chưa có dữ liệu mới.'} {snapshot?.truncated?'Graph đã được giới hạn; phạm vi ảnh hưởng có thể thiếu.':''}
          <details>
            <summary>Nguồn dữ liệu</summary>
            {snapshot?.sources.map(s=><p key={s.provider}><strong>{s.provider}</strong> · {s.state}{s.reason?' — '+s.reason:''}{s.observed_at?' · '+new Date(s.observed_at).toLocaleTimeString('vi-VN'):''}</p>)}
          </details>
        </div>
      )}

      {snapshot && (
        <div className="cloud-filter-bar">
          <SegmentedControl<HealthFilter> label="Lọc trạng thái dịch vụ" value={health} onChange={setHealth} options={[
            {value:'all',label:'Tất cả',count:total},
            {value:'critical',label:'Nghiêm trọng',count:counts.critical,tone:'critical'},
            {value:'degraded',label:'Suy giảm',count:counts.degraded,tone:'warn'},
            {value:'unknown',label:'Chưa rõ',count:counts.unknown},
            {value:'online',label:'Hoạt động',count:counts.online,tone:'ok'},
          ]}/>
          <SearchInput value={search} onChange={setSearch} placeholder="Tìm dịch vụ…" ariaLabel="Tìm dịch vụ"/>
          {selectedId && (
            <label className="cloud-depth">Ảnh hưởng
              <select aria-label="Độ sâu ảnh hưởng" value={depth} onChange={e=>update({depth:e.target.value})}>
                {[1,2,3,4,5].map(n=><option key={n} value={n}>{n} tầng</option>)}
              </select>
            </label>
          )}
          <SegmentedControl<ViewMode> label="Chế độ hiển thị" value={viewMode} onChange={setViewMode} options={[
            {value:'graph',label:<><LayoutGrid size={13} aria-hidden/>Sơ đồ</>},
            {value:'heatmap',label:<><Grid3x3 size={13} aria-hidden/>Heatmap</>},
            {value:'table',label:<><TableIcon size={13} aria-hidden/>Danh mục</>},
          ]}/>
        </div>
      )}

      {query.isPending && scope && !snapshot && <div className="cloud-empty" role="status">Đang thu thập topology…</div>}

      {snapshot && viewMode==='graph' && (
        <ServiceTopologyMap
          key={scopeKey(snapshot.scope)}
          snapshot={snapshot}
          selectedId={selectedId}
          selectedEdgeId={edgeId}
          impact={snapshot.impact?.focus===selectedId?snapshot.impact:null}
          visibleIds={new Set(filtered.map(n=>n.id))}
          onSelectNode={id=>selectService(snapshot.nodes.find(n=>n.id===id)?.service_name)}
          onSelectEdge={id=>setEdgeId(id)}
          onClear={()=>selectService(undefined)}
        />
      )}

      {snapshot && viewMode==='heatmap' && (
        <div className="cloud-workspace"><ServiceHeatmap nodes={filtered} selectedId={selectedId} onSelect={selectService}/></div>
      )}

      {snapshot && viewMode==='table' && (
        <div className="cloud-workspace cloud-table-workspace">
          <div className="cloud-table-container">
            <table className="cloud-table" aria-label="Bảng danh mục dịch vụ">
              <thead>
                <tr>
                  <th aria-sort={sort==='name'?(descending?'descending':'ascending'):'none'}><button type="button" onClick={()=>changeSort('name')}>Dịch vụ {sort==='name'?(descending?'↓':'↑'):''}</button></th>
                  <th>Loại</th>
                  {columns.slice(1).map(c=><th key={c.key} aria-sort={sort===c.key?(descending?'descending':'ascending'):'none'}><button type="button" onClick={()=>changeSort(c.key)}>{c.label} {sort===c.key?(descending?'↓':'↑'):''}</button></th>)}
                  <th aria-label="Thao tác"></th>
                </tr>
              </thead>
              <tbody>
                {sorted.length ? sorted.map(n=>{
                  const Icon=n.kind==='database'?Database:n.kind==='worker'?Cpu:n.kind==='collector'||n.kind==='field_gateway'?Radio:n.kind==='reverse_proxy'?Network:n.kind==='telemetry'?Layers:Server;
                  const StatusIcon=n.health==='online'?CheckCircle2:n.health==='degraded'?AlertTriangle:(n.health==='critical'||n.health==='offline')?AlertOctagon:HelpCircle;
                  return (
                    <tr key={n.id} className={selectedId===n.id?'selected':''} onClick={event=>{
                      event.currentTarget.querySelector<HTMLButtonElement>('.cloud-table-view-btn')?.focus();
                      selectService(n.service_name);
                    }}>
                      <td className="cloud-table-cell-name"><span className="cloud-node-icon"><Icon size={14}/></span><div><strong>{n.display_name}</strong><small>{n.service_name}</small></div></td>
                      <td><span className="cloud-kind-tag">{n.kind}</span></td>
                      <td><span className="cloud-table-pill" data-health={n.health}><StatusIcon size={12}/><span>{healthLabel[n.health]}</span></span></td>
                      <td><b>{formatMetric(n.metrics.requests)}</b></td>
                      <td><b className={(n.metrics.error_ratio?.value??0)>0.05?'cloud-txt-error':''}>{formatMetric(n.metrics.error_ratio)}</b></td>
                      <td><b>{formatMetric(n.metrics.latency_p95)}</b></td>
                      <td><button type="button" className="cloud-table-view-btn" aria-label={'Xem chi tiết '+n.display_name} onClick={e=>{e.stopPropagation();selectService(n.service_name);}}>Chi tiết <ChevronRight size={13}/></button></td>
                    </tr>
                  );
                }) : (
                  <tr><td colSpan={7} className="cloud-table-empty">Không có dịch vụ nào khớp bộ lọc.</td></tr>
                )}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {snapshot && (selectedNode||selectedEdge) && (
        <TopologyDetails snapshot={snapshot} node={selectedNode} edge={selectedEdge} impact={snapshot.impact?.focus===selectedId?snapshot.impact:null} onClose={()=>selectService(undefined)}/>
      )}
    </section>
  );
}

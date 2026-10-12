import {lazy,Suspense,useRef} from 'react';
import {useSearchParams} from 'react-router-dom';
import {Map,Network} from 'lucide-react';
import './maps.css';
import {NavAttentionDot} from '../attention/NavAttentionDot';
const Field=lazy(()=>import('../livemap/LiveMapPage').then(m=>({default:m.LiveMapPage})));
const Cloud=lazy(()=>import('../cloudtopology/CloudTopologyPage').then(m=>({default:m.CloudTopologyPage})));

export function MapPage(){
  const [params,setParams]=useSearchParams();const cloud=params.get('view')==='cloud';const tabs=useRef<(HTMLButtonElement|null)[]>([]);
  const choose=(value:boolean)=>{const next=new URLSearchParams(params);value?next.set('view','cloud'):next.delete('view');setParams(next,{replace:true});};
  return <section className="maps-page">
    <div className="map-view-tabs" role="tablist" aria-label="Loại bản đồ">
      {([{label:'Hiện trường ITS',icon:Map,scope:'its'},{label:'Dịch vụ cloud',icon:Network,scope:'service'}] as const).map(({label,icon:Icon,scope},i)=><button key={label} ref={el=>{tabs.current[i]=el;}} type="button" role="tab" id={'map-tab-'+i} aria-controls="map-view-panel" aria-selected={Number(cloud)===i} tabIndex={Number(cloud)===i?0:-1} onClick={()=>choose(i===1)} onKeyDown={e=>{if(['ArrowRight','ArrowLeft','Home','End'].includes(e.key)){e.preventDefault();const index=e.key==='Home'?0:e.key==='End'?1:1-i;choose(index===1);tabs.current[index]?.focus();}}}><Icon size={15}/>{label}<NavAttentionDot scope={scope}/></button>)}
      <span>ITS / Cloud</span>
    </div>
    <div className="map-view-panel" role="tabpanel" id="map-view-panel" aria-labelledby={'map-tab-'+Number(cloud)}>
      <Suspense fallback={<div className="map-loading" role="status">Đang tải bản đồ…</div>}>{cloud?<Cloud/>:<Field/>}</Suspense>
    </div>
  </section>;
}

import type {CloudNode,Health} from './types';
import {formatMetric,healthLabel,heatLevel,serviceTier,sortServices,tierLabel,trafficLevel} from './model';
import type {HeatLevel,ServiceTier} from './model';

const TIERS:ServiceTier[]=['gateway','services','data','infrastructure'];
const healthLevel:Record<Health,HeatLevel>={online:'ok',degraded:'warn',critical:'critical',offline:'critical',unknown:'none'};

// Severity matrix inspired by versus-incident ServiceHealthExplorer (MIT); see ../../components/versus-incident.LICENSE.
// One row per service, with the most severe health first inside each tier.
export function ServiceHeatmap({nodes,selectedId,onSelect}:{nodes:CloudNode[];selectedId:string|null;onSelect:(serviceName:string)=>void}){
  if(!nodes.length)return <div className="cloud-heatmap-empty">Không có dịch vụ khớp bộ lọc.</div>;
  return (
    <div className="cloud-heatmap-scroll">
      <table className="cloud-heatmap" aria-label="Ma trận sức khỏe dịch vụ">
        <thead><tr><th scope="col">Dịch vụ</th><th scope="col">Trạng thái</th><th scope="col">Lưu lượng</th><th scope="col">Tỷ lệ lỗi</th><th scope="col">P95</th><th scope="col">Sự cố</th></tr></thead>
        {TIERS.map(tier=>{
          const items=sortServices(nodes.filter(n=>serviceTier(n)===tier),'health');
          if(!items.length)return null;
          return (
            <tbody key={tier}>
              <tr className="cloud-heatmap-tier"><th colSpan={6} scope="rowgroup">{tierLabel[tier]}<small>{items.length}</small></th></tr>
              {items.map(n=>{
                const rps=n.metrics.requests;
                const rpsValue=rps&&rps.quality!=='unavailable'&&rps.value!=null&&Number.isFinite(rps.value)?rps.value:null;
                return (
                  <tr key={n.id} data-selected={selectedId===n.id}>
                    <th scope="row"><button type="button" aria-label={n.display_name} aria-pressed={selectedId===n.id} onClick={()=>onSelect(n.service_name)}><strong>{n.display_name}</strong><small>{n.kind}</small></button></th>
                    <td data-level={healthLevel[n.health]}>{healthLabel[n.health]}</td>
                    <td data-traffic={rpsValue==null?undefined:trafficLevel(rpsValue)}>{formatMetric(rps)}</td>
                    <td data-level={heatLevel('error_ratio',n.metrics.error_ratio)}>{formatMetric(n.metrics.error_ratio)}</td>
                    <td data-level={heatLevel('latency_p95',n.metrics.latency_p95)}>{formatMetric(n.metrics.latency_p95)}</td>
                    <td data-level={n.incidents.length?'critical':'none'}>{n.incidents.length||'—'}</td>
                  </tr>
                );
              })}
            </tbody>
          );
        })}
      </table>
    </div>
  );
}

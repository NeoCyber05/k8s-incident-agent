import React, { useState } from 'react';
import { ArrowUpRight, MapPin } from 'lucide-react';
import { Link } from 'react-router-dom';
import { StatePanel } from '../../components/StatePanel';
import { PeekPanel } from '../../components/PeekPanel';
import { FORECAST_LABEL, HEALTH_LABEL, formatEta } from '../livemap/model';
import type { ItsFieldStateResponse, ItsHealth, ItsTopologyNode } from '../livemap/types';
import {
  attentionList,
  averageScore,
  fieldAssets,
  groupBySite,
  groupByType,
  healthCounts,
  topForecasts,
} from './itsOverviewModel';

const HEALTH_ORDER: ItsHealth[] = ['online', 'degraded', 'critical', 'offline', 'unknown'];

interface ItsFieldOverviewProps {
  topology: ItsTopologyNode[];
  state: ItsFieldStateResponse;
}

export const ItsFieldOverview: React.FC<ItsFieldOverviewProps> = ({ topology, state }) => {
  const [selectedSite, setSelectedSite] = useState<string | null>(null);
  if (!state.available) {
    return (
      <StatePanel
        state="unavailable"
        title="Chưa có telemetry hiện trường"
        description="Collector ITS chưa gửi trạng thái thiết bị. Kiểm tra simulator hoặc gateway."
      />
    );
  }

  const assets = fieldAssets(topology);
  const nodes = state.nodes;
  const counts = healthCounts(assets, nodes);
  const avg = averageScore(assets, nodes);
  const types = groupByType(assets, nodes);
  const sites = groupBySite(assets, nodes, topology);
  const forecasts = topForecasts(assets, nodes, 6);
  const attention = attentionList(assets, nodes, 8);
  const site = sites.find(row => row.key === selectedSite);

  return (
    <div className="its-overview">
      <div className="its-health-strip">
        <div className="its-health-score" aria-label="Điểm sức khỏe trung bình">
          <span>Điểm sức khỏe TB</span>
          <strong>{avg ?? 'Chưa có điểm'}</strong>
          <small>{assets.length} thiết bị</small>
        </div>
        <ul className="its-health-counts" aria-label="Trạng thái thiết bị">
          {HEALTH_ORDER.map((health) => (
            <li key={health} data-health={health} data-zero={counts[health] === 0 || undefined}>
              <span>{HEALTH_LABEL[health]}</span>
              <strong>{counts[health]}</strong>
            </li>
          ))}
        </ul>
      </div>

      <div className="its-overview-grid">
        <section className="its-card" aria-label="Theo loại thiết bị">
          <h3>Theo loại thiết bị <span>{types.length} loại</span></h3>
          <ul className="its-rows">
            {types.map((row) => (
              <li key={row.key}>
                <span className="its-row-label">{row.label}</span>
                <span className="its-row-value">{row.online}/{row.total}</span>
                <span className="its-bar" aria-hidden="true">
                  {HEALTH_ORDER.map((health) =>
                    row.counts[health] > 0 ? (
                      <span key={health} data-health={health} style={{ flexGrow: row.counts[health] }} />
                    ) : null,
                  )}
                </span>
              </li>
            ))}
          </ul>
        </section>

        <section className="its-card its-sites-card" aria-label="Theo nút giao">
          <h3>Theo nút giao <span>{sites.length} nút giao</span></h3>
          {sites.length === 0 ? (
            <p className="its-empty">Chưa khai báo nút giao.</p>
          ) : (
            <ul className="its-site-grid">
              {[...sites].sort((a, b) => b.problem - a.problem).map((row) => (
                <li key={row.key}>
                  <button type="button" className="its-site-tile" onClick={() => setSelectedSite(row.key)} aria-label={`Xem nút giao ${row.label}`}
                    aria-expanded={selectedSite === row.key} data-problem={row.problem > 0 || undefined}>
                    <span className="its-site-title"><MapPin size={14} />{row.label}<ArrowUpRight size={12} /></span>
                    <span className="its-site-cells" aria-hidden="true">{HEALTH_ORDER.map(health => {
                      const count = assets.filter(asset => asset.site === row.key && (nodes[asset.id]?.health ?? 'unknown') === health).length;
                      return count > 0 ? <span key={health} data-health={health} style={{ flexGrow: count }} /> : null;
                    })}</span>
                    <span className="its-site-summary"><span>{row.total} thiết bị · {row.problem} lỗi</span><strong>{row.avgScore == null ? 'Chưa có điểm' : `${row.avgScore}/100`}</strong></span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </section>

        <section className="its-card" aria-label="Dự báo sự cố">
          <h3>Dự báo sự cố <span>{forecasts.length}</span></h3>
          {forecasts.length === 0 ? (
            <p className="its-empty">Chưa có dự báo bất thường.</p>
          ) : (
            <ul className="its-list">
              {forecasts.map((row) => (
                <li key={`${row.nodeId}-${row.forecast.kind}`}>
                  <div className="its-list-head">
                    <Link to={`/map?node=${encodeURIComponent(row.nodeId)}`}>{row.label}</Link>
                    <span className="its-tag">{FORECAST_LABEL[row.forecast.kind]}</span>
                    <span className="its-eta">~{formatEta(row.forecast.eta_seconds)}</span>
                  </div>
                  <p>{row.forecast.message}</p>
                </li>
              ))}
            </ul>
          )}
        </section>

        <section className="its-card" aria-label="Thiết bị cần chú ý">
          <h3>Thiết bị cần chú ý <span>{attention.length}</span></h3>
          {attention.length === 0 ? (
            <p className="its-empty">Chưa có thiết bị cần chú ý trong dữ liệu hiện tại.</p>
          ) : (
            <ul className="its-list">
              {attention.map((row) => (
                <li key={row.nodeId}>
                  <div className="its-list-head">
                    <Link to={`/map?node=${encodeURIComponent(row.nodeId)}`}>{row.label}</Link>
                    <span className="its-tag" data-health={row.health}>{HEALTH_LABEL[row.health]}</span>
                    {row.score !== null && <span className="its-eta">{row.score} điểm</span>}
                  </div>
                  {row.reason && <p>{row.reason}</p>}
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>
      <PeekPanel open={site !== undefined} onClose={() => setSelectedSite(null)} title={site?.label} eyebrow="Nút giao"
        ariaLabel={`Chi tiết nút giao ${site?.label ?? ''}`} focusKey={selectedSite ?? ''} scrollKey={selectedSite ?? ''}>
        {site && <>
          <p className="dashboard-detail-caption">{site.total} thiết bị · {site.problem} cần kiểm tra · Quan sát lúc {new Date(state.observed_at).toLocaleString('vi-VN')}</p>
          <ul className="its-site-devices">{assets.filter(asset => asset.site === site.key).map(asset => {
            const node = nodes[asset.id];
            return <li key={asset.id}><div><Link to={`/map?node=${encodeURIComponent(asset.id)}`}>{asset.display_name ?? asset.id}<ArrowUpRight size={12} /></Link>
              <span className="its-tag" data-health={node?.health ?? 'unknown'}>{HEALTH_LABEL[node?.health ?? 'unknown']}</span></div>
              {node?.reasons.map(reason => <p key={reason}>{reason}</p>)}
              {node && Object.keys(node.metrics).length > 0 && <dl>{Object.entries(node.metrics).map(([key, value]) => {
                const spec = asset.type?.metrics.find(metric => metric.key === key);
                return <div key={key}><dt>{spec?.label_vi ?? key}</dt><dd>{Number.isFinite(value) ? `${value.toLocaleString('vi-VN', { maximumFractionDigits: 2 })}${spec?.unit ? ` ${spec.unit}` : ''}` : 'Chưa có dữ liệu'}</dd></div>;
              })}</dl>}
            </li>;
          })}</ul>
          <Link className="button" to={`/map?node=${encodeURIComponent(site.key)}`}><MapPin size={14} />Mở trên bản đồ ITS</Link>
        </>}
      </PeekPanel>
    </div>
  );
};

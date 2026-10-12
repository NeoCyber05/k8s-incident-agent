import React from 'react';
import { Link } from 'react-router-dom';
import { StatePanel } from '../../components/StatePanel';
import { FORECAST_LABEL, HEALTH_LABEL, formatEta } from '../livemap/model';
import type { ItsCorridor, ItsFieldStateResponse, ItsHealth, ItsTopologyNode } from '../livemap/types';
import {
  attentionList,
  averageScore,
  fieldAssets,
  filterByCorridor,
  groupByCorridor,
  groupBySite,
  groupByType,
  healthCounts,
  topForecasts,
} from './itsOverviewModel';

const HEALTH_ORDER: ItsHealth[] = ['online', 'degraded', 'critical', 'offline', 'unknown'];

interface ItsFieldOverviewProps {
  topology: ItsTopologyNode[];
  state: ItsFieldStateResponse;
  corridors: ItsCorridor[];
  corridorId: string;
  onSelectCorridor: (corridorId: string) => void;
}

export const ItsFieldOverview: React.FC<ItsFieldOverviewProps> = ({ topology, state, corridors, corridorId, onSelectCorridor }) => {
  if (!state.available) {
    return (
      <StatePanel
        state="unavailable"
        title="Chưa có telemetry hiện trường"
        description="Collector ITS chưa gửi trạng thái thiết bị. Kiểm tra simulator hoặc gateway."
      />
    );
  }

  const corridor = corridors.find((c) => c.id === corridorId);
  const assets = filterByCorridor(fieldAssets(topology), corridor);
  const nodes = state.nodes;
  const counts = healthCounts(assets, nodes);
  const avg = averageScore(assets, nodes);
  const types = groupByType(assets, nodes);
  const areas = corridor ? groupBySite(assets, nodes, topology) : groupByCorridor(assets, nodes, corridors);
  const forecasts = topForecasts(assets, nodes, 6);
  const attention = attentionList(assets, nodes, 8);

  return (
    <div className="its-overview">
      <div className="its-health-strip">
        <ul className="its-health-counts" aria-label="Trạng thái thiết bị">
          {HEALTH_ORDER.map((health) => (
            <li key={health} data-health={health}>
              <span>{HEALTH_LABEL[health]}</span>
              <strong>{counts[health]}</strong>
            </li>
          ))}
        </ul>
        <div className="its-health-score" aria-label="Điểm sức khỏe trung bình">
          <strong>{avg ?? 'Chưa có điểm'}</strong>
          <span>điểm sức khỏe TB · {assets.length} thiết bị</span>
        </div>
      </div>

      <div className="its-overview-grid">
        <section className="its-card" aria-label="Theo loại thiết bị">
          <h3>Theo loại thiết bị</h3>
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

        <section className="its-card" aria-label={corridor ? 'Theo site' : 'Theo tuyến'}>
          <h3>{corridor ? `Theo site · ${corridor.name}` : 'Theo tuyến'}</h3>
          {areas.length === 0 ? (
            <p className="its-empty">Chưa khai báo tuyến.</p>
          ) : (
            <ul className="its-rows">
              {areas.map((row) => {
                const content = (
                  <>
                    <span className="its-row-label">{row.label}</span>
                    <span className="its-row-value" data-problem={row.problem > 0 || undefined}>{row.problem}/{row.total} lỗi</span>
                    <span className="its-row-score">{row.avgScore ?? 'Chưa có điểm'}</span>
                  </>
                );
                return (
                  <li key={row.key}>
                    {corridor ? content : (
                      <button type="button" className="its-row-button" onClick={() => onSelectCorridor(row.key)}>{content}</button>
                    )}
                  </li>
                );
              })}
            </ul>
          )}
        </section>

        <section className="its-card" aria-label="Dự báo sự cố">
          <h3>Dự báo sự cố</h3>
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
          <h3>Thiết bị cần chú ý</h3>
          {attention.length === 0 ? (
            <p className="its-empty">Tất cả thiết bị hoạt động bình thường.</p>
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
    </div>
  );
};

import React from 'react';
import { Link } from 'react-router-dom';
import { StatePanel } from '../../components/StatePanel';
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

        <section className="its-card" aria-label="Theo nút giao">
          <h3>Theo nút giao <span>{sites.length}</span></h3>
          {sites.length === 0 ? (
            <p className="its-empty">Chưa khai báo nút giao.</p>
          ) : (
            <ul className="its-rows">
              {sites.map((row) => (
                <li key={row.key}>
                  <span className="its-row-label">{row.label}</span>
                  <span className="its-row-value" data-problem={row.problem > 0 || undefined}>{row.problem}/{row.total} lỗi</span>
                  <span className="its-row-score">{row.avgScore ?? 'Chưa có điểm'}</span>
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

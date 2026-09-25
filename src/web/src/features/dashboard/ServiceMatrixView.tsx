import React from 'react';
import { CheckCircle2, ExternalLink, Server, XCircle, Zap } from 'lucide-react';
import { StatusBadge } from '../../components/StatusBadge';
import { MonitoredService, ScrapeTarget } from '../../api/types';

interface ServiceMatrixViewProps {
  services: MonitoredService[];
  targets: ScrapeTarget[];
}

export const ServiceMatrixView: React.FC<ServiceMatrixViewProps> = ({
  services = [],
  targets = [],
}) => {
  return (
    <section className="service-matrix-panel" aria-label="Dịch vụ và scrape target">
      <div className="section-title-row">
        <div>
          <h3>Dịch vụ & scrape target</h3>
          <p className="subtle">Dịch vụ đã đăng ký và mẫu CPU từ Prometheus. Không có mẫu không đồng nghĩa dịch vụ ngừng chạy.</p>
        </div>
      </div>

      <div className="table-scroll">
        <table className="incident-table service-table">
          <thead>
            <tr>
              <th>Dịch vụ</th>
              <th>Vai trò</th>
              <th>Cổng</th>
              <th>CPU (core)</th>
              <th>Trạng thái</th>
              <th>Scrape target</th>
              <th>Thời gian scrape</th>
              <th>Thao tác</th>
            </tr>
          </thead>
          <tbody>
            {services.map((svc) => {
              const matchedTarget = svc.namespace
                ? targets.find((t) => t.namespace === svc.namespace && t.pod?.replace(/-[a-z0-9]{8,10}-[a-z0-9]{5}$/, '') === svc.name && t.job === 'istio-mesh')
                : svc.scrape_job ? targets.find((t) => t.job === svc.scrape_job) : undefined;
              const isUp = svc.status === 'UP' || matchedTarget?.health === 'up';
              const isDown = svc.status === 'DOWN' || matchedTarget?.health === 'down';

              return (
                <tr key={svc.name} className="service-row">
                  <td className="service-name-cell">
                    <Server size={14} className="service-icon" />
                    <strong>{svc.name}</strong>
                  </td>
                  <td>
                    <span className="service-role-tag">{svc.type}</span>
                  </td>
                  <td className="mono">{svc.port == null ? '—' : `${svc.port} / HTTP`}</td>
                  <td className="mono">{svc.cpu_cores == null ? 'Chưa có mẫu' : svc.cpu_cores.toFixed(4)}</td>
                  <td>
                    <StatusBadge tone={isUp ? 'success' : isDown ? 'danger' : 'info'}>
                      {isUp ? (
                        <>
                          <CheckCircle2 size={11} className="service-status-icon" /> Hoạt động
                        </>
                      ) : isDown ? (
                        <>
                          <XCircle size={11} className="service-status-icon" /> Mất kết nối
                        </>
                      ) : 'Chưa quan sát'}
                    </StatusBadge>
                  </td>
                  <td>
                    {matchedTarget ? (
                      <span className="mono subtle service-scrape-url">{matchedTarget.scrape_url}</span>
                    ) : (
                      <span className="subtle">Dịch vụ gốc</span>
                    )}
                  </td>
                  <td>
                    {matchedTarget ? (
                      <span className="mono">{matchedTarget.last_duration_ms} ms</span>
                    ) : (
                      <span className="subtle">Chưa quan sát</span>
                    )}
                  </td>
                  <td>
                    <div className="table-actions">
                      {svc.endpoint && <a
                        href={svc.endpoint}
                        target="_blank"
                        rel="noreferrer"
                        className="button button-ghost button-xs"
                      >
                        <ExternalLink size={12} />
                        <span>Mở URL</span>
                      </a>}
                      {svc.name === 'sample-service' && (
                        <a href="/lab" className="button button-ghost button-xs">
                          <Zap size={12} />
                          <span>Mô phỏng</span>
                        </a>
                      )}
                    </div>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </section>
  );
};

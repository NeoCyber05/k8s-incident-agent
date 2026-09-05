import React from 'react';
import { CheckCircle2, ExternalLink, Server, XCircle, Zap } from 'lucide-react';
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
    <section className="service-matrix-panel" aria-label="Services and Scrape Targets">
      <div className="section-title-row">
        <div>
          <h3>Services & Scrape Targets</h3>
          <p className="subtle">
            Service status, ports, and Prometheus scrape durations
          </p>
        </div>
      </div>

      <div className="table-scroll">
        <table className="incident-table service-table">
          <thead>
            <tr>
              <th>Service</th>
              <th>Role</th>
              <th>Port</th>
              <th>Status</th>
              <th>Scrape Target</th>
              <th>Scrape Duration</th>
              <th>Actions</th>
            </tr>
          </thead>
          <tbody>
            {services.map((svc) => {
              const matchedTarget = targets.find(
                (t) => t.job === svc.scrape_job || t.scrape_url.includes(String(svc.port))
              );
              const isUp = svc.status === 'UP' || matchedTarget?.health === 'up';

              return (
                <tr key={svc.name} className="service-row">
                  <td className="service-name-cell">
                    <Server size={14} className="service-icon" />
                    <strong>{svc.name}</strong>
                  </td>
                  <td>
                    <span className="service-role-tag">{svc.type}</span>
                  </td>
                  <td className="mono">{svc.port} / HTTP</td>
                  <td>
                    <span
                      className="badge badge-square"
                      data-tone={isUp ? 'success' : 'danger'}
                    >
                      {isUp ? (
                        <>
                          <CheckCircle2 size={11} style={{ marginRight: 4 }} /> Hoạt động
                        </>
                      ) : (
                        <>
                          <XCircle size={11} style={{ marginRight: 4 }} /> Mất kết nối
                        </>
                      )}
                    </span>
                  </td>
                  <td>
                    {matchedTarget ? (
                      <span className="mono subtle" style={{ fontSize: 11 }}>
                        {matchedTarget.scrape_url}
                      </span>
                    ) : (
                      <span className="subtle">Native Service</span>
                    )}
                  </td>
                  <td>
                    {matchedTarget ? (
                      <span className="mono">{matchedTarget.last_duration_ms} ms</span>
                    ) : (
                      <span className="subtle">—</span>
                    )}
                  </td>
                  <td>
                    <div className="table-actions">
                      <a
                        href={svc.endpoint}
                        target="_blank"
                        rel="noreferrer"
                        className="button button-ghost button-xs"
                      >
                        <ExternalLink size={12} />
                        <span>Mở URL</span>
                      </a>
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

import React, { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { ArrowRight, Filter, FlaskConical, RotateCw, Search, ShieldAlert, X } from 'lucide-react';
import { fetchAlerts } from '../../api/client';
import { useEventStream } from '../../api/sse';
import { alertStatusLabel, severityLabel } from './presentation';

const statusTone = (status: string) => (status === 'FIRING' ? 'danger' : 'success');
const severityTone = (severity: string) =>
  severity === 'critical' ? 'danger' : severity === 'warning' ? 'warning' : 'info';

export const AlertListPage: React.FC = () => {
  const [severity, setSeverity] = useState('');
  const [status, setStatus] = useState('');
  const [searchQuery, setSearchQuery] = useState('');

  const { data, isLoading, error, refetch, isFetching } = useQuery({
    queryKey: ['alerts', { severity, status }],
    queryFn: () => fetchAlerts({ severity: severity || undefined, status: status || undefined }),
  });

  useEventStream(['alert'], () => refetch());

  const alerts = data?.items ?? [];
  const filteredAlerts = alerts.filter((alert) => {
    const query = searchQuery.trim().toLowerCase();
    if (!query) return true;
    return [alert.alert_name, alert.service, alert.fingerprint, alert.annotations.summary]
      .filter(Boolean)
      .some((value) => value!.toLowerCase().includes(query));
  });

  const firingCount = alerts.filter((alert) => alert.status === 'FIRING').length;
  const criticalCount = alerts.filter((alert) => alert.severity === 'critical').length;
  const resolvedCount = alerts.filter((alert) => alert.status === 'RESOLVED').length;

  return (
    <>
      <section className="triage-strip" aria-labelledby="triage-title">
        <div className="triage-lead">
          <p className="eyebrow">Vận hành thời gian thực</p>
          <h2 id="triage-title">Tổng quan sự cố</h2>
          <p>Tín hiệu từ Prometheus và Alertmanager, được sắp xếp để ưu tiên xử lý.</p>
        </div>
        <div className="metric" data-tone="danger">
          <span className="metric-label">Đang xảy ra</span>
          <strong className="metric-value">{firingCount}</strong>
        </div>
        <div className="metric" data-tone="warning">
          <span className="metric-label">Nghiêm trọng</span>
          <strong className="metric-value">{criticalCount}</strong>
        </div>
        <div className="metric" data-tone="success">
          <span className="metric-label">Đã khôi phục</span>
          <strong className="metric-value">{resolvedCount}</strong>
        </div>
      </section>

      <section className="data-panel" aria-label="Danh sách sự cố">
        <div className="toolbar">
          <div className="search-field">
            <Search size={15} />
            <input
              aria-label="Tìm kiếm sự cố"
              placeholder="Tên sự cố, dịch vụ hoặc fingerprint…"
              value={searchQuery}
              onChange={(event) => setSearchQuery(event.target.value)}
            />
            {searchQuery && (
              <button
                className="button button-ghost button-icon search-clear"
                onClick={() => setSearchQuery('')}
                aria-label="Xóa tìm kiếm"
              >
                <X size={14} />
              </button>
            )}
          </div>
          <div className="filters">
            <span className="filter-label"><Filter size={14} /> Lọc tín hiệu</span>
            <select
              className="select"
              aria-label="Lọc theo mức độ"
              value={severity}
              onChange={(event) => setSeverity(event.target.value)}
            >
              <option value="">Mọi mức độ</option>
              <option value="critical">Nghiêm trọng</option>
              <option value="warning">Cảnh báo</option>
              <option value="info">Thông tin</option>
            </select>
            <select
              className="select"
              aria-label="Lọc theo trạng thái"
              value={status}
              onChange={(event) => setStatus(event.target.value)}
            >
              <option value="">Mọi trạng thái</option>
              <option value="FIRING">Đang xảy ra</option>
              <option value="RESOLVED">Đã khôi phục</option>
            </select>
          </div>
          <div style={{ display: 'flex', gap: '8px', alignItems: 'center' }}>
            <Link to="/lab" className="button button-primary">
              <FlaskConical size={14} />
              <span>Mở mô phỏng</span>
            </Link>
            <button
              className="button button-icon"
              onClick={() => refetch()}
              disabled={isFetching}
              aria-label="Làm mới danh sách"
            >
              <RotateCw size={15} className={isFetching ? 'is-spinning' : ''} />
            </button>
          </div>
        </div>

        {isLoading && (
          <div className="state-panel">
            <RotateCw size={22} className="is-spinning" />
            <strong>Đang đồng bộ tín hiệu</strong>
            <p>Đang tải cảnh báo mới nhất từ hệ thống quan sát.</p>
          </div>
        )}
        {error && (
          <div className="error-panel" role="alert">
            <ShieldAlert size={18} />
            <span>Lỗi tải danh sách sự cố: {(error as Error).message}</span>
          </div>
        )}
        {!isLoading && !error && (
          <div className="table-scroll">
            <table className="incident-table">
              <thead>
                <tr>
                  <th>Trạng thái</th>
                  <th>Mức độ</th>
                  <th>Tín hiệu</th>
                  <th>Dịch vụ</th>
                  <th>Tóm tắt</th>
                  <th>Bắt đầu</th>
                  <th aria-label="Hành động" />
                </tr>
              </thead>
              <tbody>
                {filteredAlerts.length === 0 ? (
                  <tr>
                    <td colSpan={7}>
                      <div className="state-panel">
                        <ShieldAlert size={25} />
                        <strong>Không có tín hiệu phù hợp</strong>
                        <p>
                          Điều chỉnh bộ lọc hoặc <Link to="/lab">mở mô phỏng</Link> để tạo một kịch bản thử nghiệm.
                        </p>
                      </div>
                    </td>
                  </tr>
                ) : (
                  filteredAlerts.map((alert) => {
                    const isBenchmark = Boolean(
                      alert.labels?.benchmark_suite || alert.alert_name.startsWith('AIOpsLab')
                    );
                    const signal =
                      alert.severity === 'critical'
                        ? 'var(--danger)'
                        : alert.severity === 'warning'
                        ? 'var(--warning)'
                        : 'var(--info)';
                    return (
                      <tr
                        className="incident-row"
                        key={alert.id}
                        style={{ '--signal': signal } as React.CSSProperties}
                      >
                        <td>
                          <span className="badge badge-dot" data-tone={statusTone(alert.status)}>
                            {alertStatusLabel(alert.status)}
                          </span>
                        </td>
                        <td>
                          <span className="badge badge-square" data-tone={severityTone(alert.severity)}>
                            {severityLabel(alert.severity)}
                          </span>
                        </td>
                        <td>
                          <div className="incident-name">
                            {alert.alert_name}{' '}
                            {isBenchmark && (
                              <span className="badge badge-square" data-tone="info">
                                Lab
                              </span>
                            )}
                          </div>
                          <div className="fingerprint">{alert.fingerprint}</div>
                        </td>
                        <td>
                          <span className="service-tag">{alert.service}</span>
                        </td>
                        <td>
                          <div className="incident-summary" title={alert.annotations.summary || ''}>
                            {alert.annotations.summary || 'Chưa có mô tả chi tiết'}
                          </div>
                        </td>
                        <td className="mono">{new Date(alert.starts_at).toLocaleTimeString()}</td>
                        <td>
                          <Link className="table-link" to={`/alerts/${alert.id}`}>
                            Mở RCA <ArrowRight size={13} />
                          </Link>
                        </td>
                      </tr>
                    );
                  })
                )}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </>
  );
};

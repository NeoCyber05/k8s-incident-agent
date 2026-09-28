import React, { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Link, useSearchParams } from 'react-router-dom';
import { FlaskConical, RotateCw, Search, X } from 'lucide-react';
import { PageHeader } from '../../components/PageHeader';
import { StatePanel } from '../../components/StatePanel';
import { StatusBadge } from '../../components/StatusBadge';
import { StatusSummary } from '../../components/StatusSummary';
import { Toolbar } from '../../components/Toolbar';
import { AlertListFilters, alertKeys, fetchAlerts } from './api';
import { alertStatusLabel, severityLabel } from './presentation';
import './alerts.css';

const statusTone = (status: string) => (status === 'FIRING' ? 'danger' : 'success');
const severityTone = (severity: string) =>
  severity === 'critical' ? 'danger' : severity === 'warning' ? 'warning' : 'info';

const ALLOWED_SEVERITY = new Set(['critical', 'warning', 'info']);
const ALLOWED_STATUS = new Set(['FIRING', 'RESOLVED']);

function filtersFromSearch(searchParams: URLSearchParams): AlertListFilters {
  const filters: AlertListFilters = {};
  const severity = searchParams.get('severity');
  const status = searchParams.get('status');
  if (severity && ALLOWED_SEVERITY.has(severity)) filters.severity = severity;
  if (status && ALLOWED_STATUS.has(status)) filters.status = status;
  return filters;
}

export const AlertListPage: React.FC = () => {
  const [searchParams, setSearchParams] = useSearchParams();
  const [searchQuery, setSearchQuery] = useState('');
  const filters = useMemo(() => filtersFromSearch(searchParams), [searchParams]);
  const severity = filters.severity ?? '';
  const status = filters.status ?? '';

  const updateFilter = (key: 'severity' | 'status', value: string) => {
    const nextFilters: AlertListFilters = { ...filters };
    if (key === 'severity') {
      if (value && ALLOWED_SEVERITY.has(value)) nextFilters.severity = value;
      else delete nextFilters.severity;
    } else if (value && ALLOWED_STATUS.has(value)) {
      nextFilters.status = value;
    } else {
      delete nextFilters.status;
    }
    const next = new URLSearchParams();
    if (nextFilters.severity) next.set('severity', nextFilters.severity);
    if (nextFilters.status) next.set('status', nextFilters.status);
    setSearchParams(next);
  };

  const { data, isLoading, error, refetch, isFetching } = useQuery({
    queryKey: alertKeys.list(filters),
    queryFn: () => fetchAlerts(filters),
  });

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
    <div className="alert-list">
      <PageHeader
        eyebrow="Vận hành"
        title="Cảnh báo"
        description="Tín hiệu cảnh báo kỹ thuật từ Prometheus và Alertmanager."
        actions={
          <>
            <Link to="/" className="button button-ghost">
              <span>Hàng đợi sự cố</span>
            </Link>
            <Link to="/lab" className="button button-primary">
              <FlaskConical size={14} />
              <span>Mở mô phỏng</span>
            </Link>
            <button
              type="button"
              className="button button-icon"
              onClick={() => refetch()}
              disabled={isFetching}
              aria-label="Làm mới danh sách"
            >
              <RotateCw size={15} className={isFetching ? 'is-spinning' : ''} />
            </button>
          </>
        }
      />

      <section aria-label="Tổng quan cảnh báo">
        <StatusSummary
          items={[
            { label: 'Đang xảy ra', value: firingCount },
            { label: 'Nghiêm trọng', value: criticalCount },
            { label: 'Đã khôi phục', value: resolvedCount },
          ]}
        />
      </section>

      <section className="data-panel" aria-label="Danh sách cảnh báo">
        <Toolbar>
          <div className="search-field">
            <Search size={15} />
            <input
              aria-label="Tìm kiếm cảnh báo"
              placeholder="Tên cảnh báo, dịch vụ hoặc fingerprint…"
              value={searchQuery}
              onChange={(event) => setSearchQuery(event.target.value)}
            />
            {searchQuery && (
              <button
                type="button"
                className="button button-ghost button-icon search-clear"
                onClick={() => setSearchQuery('')}
                aria-label="Xóa tìm kiếm"
              >
                <X size={14} />
              </button>
            )}
          </div>
          <div className="filters">
            <div className="filter-field">
              <label htmlFor="alert-severity">Mức độ</label>
              <select
                id="alert-severity"
                className="select"
                value={severity}
                onChange={(event) => updateFilter('severity', event.target.value)}
              >
                <option value="">Mọi mức độ</option>
                <option value="critical">Nghiêm trọng</option>
                <option value="warning">Cảnh báo</option>
                <option value="info">Thông tin</option>
              </select>
            </div>
            <div className="filter-field">
              <label htmlFor="alert-status">Trạng thái</label>
              <select
                id="alert-status"
                className="select"
                value={status}
                onChange={(event) => updateFilter('status', event.target.value)}
              >
                <option value="">Mọi trạng thái</option>
                <option value="FIRING">Đang xảy ra</option>
                <option value="RESOLVED">Đã khôi phục</option>
              </select>
            </div>
          </div>
        </Toolbar>

        {isLoading && (
          <StatePanel
            state="loading"
            title="Đang đồng bộ tín hiệu"
            description="Đang tải cảnh báo mới nhất từ hệ thống quan sát."
          />
        )}
        {error && (
          <StatePanel
            state="error"
            title="Lỗi tải danh sách cảnh báo"
            description={(error as Error).message}
            action={
              <button type="button" className="button" onClick={() => refetch()}>
                Thử lại
              </button>
            }
          />
        )}
        {!isLoading && !error && filteredAlerts.length === 0 && (
          <StatePanel
            state="empty"
            title="Không có cảnh báo phù hợp"
            description={
              <>
                Điều chỉnh bộ lọc hoặc <Link to="/lab">mở mô phỏng</Link> để tạo một kịch bản thử nghiệm.
              </>
            }
          />
        )}
        {!isLoading && !error && filteredAlerts.length > 0 && (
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
                </tr>
              </thead>
              <tbody>
                {filteredAlerts.map((alert) => {
                  const isBenchmark = Boolean(
                    alert.labels?.benchmark_suite || alert.alert_name.startsWith('AIOpsLab'),
                  );
                  const signal =
                    alert.severity === 'critical'
                      ? 'var(--token-danger)'
                      : alert.severity === 'warning'
                        ? 'var(--token-warning)'
                        : 'var(--token-accent)';
                  return (
                    <tr
                      className="incident-row"
                      key={alert.id}
                      style={{ '--signal': signal } as React.CSSProperties}
                    >
                      <td>
                        <StatusBadge tone={statusTone(alert.status)}>
                          {alertStatusLabel(alert.status)}
                        </StatusBadge>
                      </td>
                      <td>
                        <StatusBadge tone={severityTone(alert.severity)}>
                          {severityLabel(alert.severity)}
                        </StatusBadge>
                      </td>
                      <td>
                        <Link className="incident-identity" to={`/alerts/${alert.id}`}>
                          <div className="incident-name">
                            {alert.alert_name}{' '}
                            {isBenchmark && <StatusBadge tone="info">Lab</StatusBadge>}
                          </div>
                          <div className="fingerprint">{alert.fingerprint}</div>
                        </Link>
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
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
};

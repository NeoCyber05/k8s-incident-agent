import React, { useMemo } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Link, useSearchParams } from 'react-router-dom';
import { BellRing, GitBranch, RotateCw, Search, X } from 'lucide-react';
import { PageHeader } from '../../components/PageHeader';
import { StatePanel } from '../../components/StatePanel';
import { StatusBadge, type StatusBadgeTone } from '../../components/StatusBadge';
import { StatusSummary } from '../../components/StatusSummary';
import { Toolbar } from '../../components/Toolbar';
import {
  fetchIncidents,
  fetchIncidentSummary,
  incidentKeys,
  readIncidentFilters,
} from './api';
import type { IncidentFilters, IncidentSeverity, IncidentStatus } from './types';
import './incidents.css';

const statusTone = (status: IncidentStatus): StatusBadgeTone => {
  switch (status) {
    case 'OPEN':
      return 'danger';
    case 'RECOVERY_PENDING':
      return 'warning';
    case 'CLOSED':
      return 'success';
    default:
      return 'neutral';
  }
};

const statusLabel = (status: IncidentStatus): string => {
  switch (status) {
    case 'OPEN':
      return 'Đang mở';
    case 'RECOVERY_PENDING':
      return 'Chờ khôi phục';
    case 'CLOSED':
      return 'Đã đóng';
    default:
      return status;
  }
};

const severityTone = (severity: IncidentSeverity): StatusBadgeTone => {
  switch (severity) {
    case 'critical':
      return 'danger';
    case 'warning':
      return 'warning';
    case 'info':
      return 'info';
    case 'unknown':
    default:
      return 'neutral';
  }
};

const severityLabel = (severity: IncidentSeverity): string => {
  switch (severity) {
    case 'critical':
      return 'Nghiêm trọng';
    case 'warning':
      return 'Cảnh báo';
    case 'info':
      return 'Thông tin';
    case 'unknown':
    default:
      return 'Chưa rõ mức độ';
  }
};

function formatTimestamp(isoString: string): string {
  try {
    const date = new Date(isoString);
    if (isNaN(date.getTime())) return isoString;
    return date.toLocaleString();
  } catch {
    return isoString;
  }
}

export const IncidentQueuePage: React.FC = () => {
  const [searchParams, setSearchParams] = useSearchParams();
  const filters = useMemo(() => readIncidentFilters(searchParams), [searchParams]);

  const updateFilters = (changes: Partial<IncidentFilters>) => {
    const nextFilters = { ...filters, ...changes };
    const next = new URLSearchParams();

    if (nextFilters.status) next.set('status', nextFilters.status);
    if (nextFilters.current_severity) next.set('severity', nextFilters.current_severity);
    if (nextFilters.subject_kind) next.set('subject_kind', nextFilters.subject_kind);
    if (nextFilters.subject_id) next.set('subject_id', nextFilters.subject_id);
    if (nextFilters.search) next.set('search', nextFilters.search);
    if (nextFilters.cursor) next.set('cursor', nextFilters.cursor);

    setSearchParams(next);
  };

  const {
    data: incidentsData,
    isLoading,
    error,
    refetch,
    isFetching,
  } = useQuery({
    queryKey: incidentKeys.list(filters),
    queryFn: () => fetchIncidents(filters),
    refetchInterval: 10_000,
  });

  const { data: summaryData } = useQuery({
    queryKey: incidentKeys.summary(),
    queryFn: () => fetchIncidentSummary(),
    refetchInterval: 10_000,
  });

  const incidents = incidentsData?.items ?? [];
  const hasActiveFilters = Boolean(
    filters.status || filters.current_severity || filters.search || filters.subject_kind,
  );

  return (
    <div className="incident-queue-page">
      <PageHeader
        eyebrow="Vận hành"
        title="Sự cố"
        description="Hàng đợi xử lý sự cố vận hành tập trung, gom nhóm từ các tín hiệu cảnh báo."
        actions={
          <>
            <Link to="/alerts" className="button button-ghost" aria-label="Xem cảnh báo thô">
              <BellRing size={14} />
              <span>Cảnh báo thô</span>
            </Link>
            <button
              type="button"
              className="button button-icon"
              onClick={() => refetch()}
              disabled={isFetching}
              aria-label="Làm mới hàng đợi"
            >
              <RotateCw size={15} className={isFetching ? 'is-spinning' : ''} />
            </button>
          </>
        }
      />

      <section aria-label="Tổng quan hàng đợi sự cố">
        <StatusSummary
          items={[
            { label: 'Đang mở', value: summaryData?.open_count ?? 0 },
            { label: 'Nghiêm trọng', value: summaryData?.critical_count ?? 0 },
            { label: 'Chờ khôi phục', value: summaryData?.recovery_pending_count ?? 0 },
            { label: 'Đã đóng', value: summaryData?.closed_count ?? 0 },
          ]}
        />
      </section>

      <section className="data-panel" aria-label="Danh sách sự cố">
        <Toolbar>
          <div className="search-field">
            <Search size={15} />
            <input
              id="incident-search-input"
              aria-label="Tìm kiếm sự cố"
              placeholder="Tìm theo tiêu đề, đối tượng, mã sự cố…"
              value={filters.search ?? ''}
              onChange={(e) => updateFilters({ search: e.target.value.trim() || undefined })}
            />
            {filters.search && (
              <button
                type="button"
                className="button button-ghost button-icon search-clear"
                onClick={() => updateFilters({ search: undefined })}
                aria-label="Xóa tìm kiếm"
              >
                <X size={14} />
              </button>
            )}
          </div>
          <div className="filters">
            <div className="incident-filter-field">
              <label htmlFor="incident-status-select">Trạng thái sự cố</label>
              <select
                id="incident-status-select"
                aria-label="Trạng thái sự cố"
                className="select"
                value={filters.status ?? ''}
                onChange={(e) =>
                  updateFilters({
                    status: (e.target.value as IncidentStatus) || undefined,
                  })
                }
              >
                <option value="">Mọi trạng thái</option>
                <option value="OPEN">Đang mở</option>
                <option value="RECOVERY_PENDING">Chờ khôi phục</option>
                <option value="CLOSED">Đã đóng</option>
              </select>
            </div>
            <div className="incident-filter-field">
              <label htmlFor="incident-severity-select">Mức độ nghiêm trọng</label>
              <select
                id="incident-severity-select"
                aria-label="Mức độ nghiêm trọng"
                className="select"
                value={filters.current_severity ?? ''}
                onChange={(e) =>
                  updateFilters({
                    current_severity: (e.target.value as IncidentSeverity) || undefined,
                  })
                }
              >
                <option value="">Mọi mức độ</option>
                <option value="critical">Nghiêm trọng</option>
                <option value="warning">Cảnh báo</option>
                <option value="info">Thông tin</option>
                <option value="unknown">Chưa rõ mức độ</option>
              </select>
            </div>
          </div>
        </Toolbar>

        {isLoading && (
          <StatePanel
            state="loading"
            title="Đang tải sự cố"
            description="Đang tải danh sách sự cố từ hệ thống vận hành."
          />
        )}

        {error && (
          <StatePanel
            state="error"
            title="Lỗi tải danh sách sự cố"
            description={(error as Error).message}
            action={
              <button type="button" className="button" onClick={() => refetch()}>
                Thử lại
              </button>
            }
          />
        )}

        {!isLoading && !error && incidents.length === 0 && (
          <StatePanel
            state="empty"
            title={hasActiveFilters ? 'Không tìm thấy sự cố phù hợp' : 'Không có sự cố'}
            description={
              hasActiveFilters
                ? 'Điều chỉnh bộ lọc để xem các sự cố khác.'
                : 'Sự cố sẽ xuất hiện khi Alertmanager gửi cảnh báo tới hệ thống. Chọn một lỗi ở Mô phỏng để bắt đầu.'
            }
            action={!hasActiveFilters ? <Link className="button" to="/lab">Chọn lỗi mô phỏng</Link> : undefined}
          />
        )}

        {!isLoading && !error && incidents.length > 0 && (
          <div className="table-scroll">
            <table className="incident-queue-table">
              <thead>
                <tr>
                  <th>Sự cố</th>
                  <th>Trạng thái</th>
                  <th>Mức độ</th>
                  <th>Đối tượng</th>
                  <th>Cảnh báo</th>
                  <th>Hoạt động gần nhất</th>
                  <th>Thao tác</th>
                </tr>
              </thead>
              <tbody>
                {incidents.map((item) => (
                  <tr key={item.id} className="incident-queue-row">
                    <td className="incident-title-cell">
                      <Link
                        to={`/incidents/${item.id}`}
                        className="incident-title-link"
                        title={item.title}
                      >
                        {item.title}
                      </Link>
                    </td>
                    <td>
                      <StatusBadge tone={statusTone(item.status)}>
                        {statusLabel(item.status)}
                      </StatusBadge>
                    </td>
                    <td>
                      <StatusBadge tone={severityTone(item.current_severity)}>
                        {severityLabel(item.current_severity)}
                      </StatusBadge>
                    </td>
                    <td>
                      <span
                        className="incident-subject-tag"
                        data-kind={item.primary_subject.kind}
                      >
                        {item.primary_subject.display_name}
                      </span>
                    </td>
                    <td>
                      <span title={item.correlation_rule_label}>
                        {item.alert_count} cảnh báo
                      </span>
                    </td>
                    <td className="incident-activity-cell">
                      <span className="incident-activity-time">
                        {formatTimestamp(item.last_operational_activity_at)}
                      </span>
                      {item.activity_time_estimated && (
                        <span className="incident-estimated-tag">
                          Thời điểm gần nhất (ước tính)
                        </span>
                      )}
                    </td>
                    <td className="incident-actions-cell">
                      <Link
                        to={`/incidents/${item.id}`}
                        className="incident-inspect-btn"
                        aria-label={`Xem sự cố ${item.id}`}
                      >
                        <GitBranch size={12} aria-hidden="true" />
                        <span>Điều tra</span>
                      </Link>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
};

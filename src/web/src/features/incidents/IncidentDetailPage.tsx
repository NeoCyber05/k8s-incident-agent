import React from 'react';
import { useQuery } from '@tanstack/react-query';
import { Link, useParams } from 'react-router-dom';
import {
  BellRing,
  CheckCircle2,
  ChevronRight,
  Clock,
  ExternalLink,
  Layers,
  MessageSquareText,
  RotateCw,
  Server,
  ShieldAlert,
} from 'lucide-react';
import { PageHeader } from '../../components/PageHeader';
import { StatePanel } from '../../components/StatePanel';
import { StatusBadge, type StatusBadgeTone } from '../../components/StatusBadge';
import { fetchIncident, incidentKeys } from './api';
import type { IncidentSeverity, IncidentStatus } from './types';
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

const rcaStateLabel = (state: string | null): string => {
  switch (state) {
    case 'COMPLETED':
      return 'Đã hoàn thành';
    case 'ANALYZING':
    case 'COLLECTING_CONTEXT':
      return 'Đang phân tích';
    case 'QUEUED':
      return 'Đang chờ xử lý';
    case 'FAILED':
      return 'Phân tích thất bại';
    case 'INSUFFICIENT_DATA':
      return 'Thiếu dữ liệu';
    default:
      return 'Chưa phân tích';
  }
};

const rcaStateTone = (state: string | null): StatusBadgeTone => {
  switch (state) {
    case 'COMPLETED':
      return 'success';
    case 'ANALYZING':
    case 'COLLECTING_CONTEXT':
      return 'info';
    case 'FAILED':
      return 'danger';
    case 'INSUFFICIENT_DATA':
      return 'warning';
    default:
      return 'neutral';
  }
};

function formatTimestamp(isoString: string | null): string {
  if (!isoString) return '—';
  try {
    const date = new Date(isoString);
    if (isNaN(date.getTime())) return isoString;
    return date.toLocaleString();
  } catch {
    return isoString;
  }
}

export const IncidentDetailPage: React.FC = () => {
  const { id } = useParams<{ id: string }>();

  const {
    data: incident,
    isLoading,
    error,
    refetch,
    isFetching,
  } = useQuery({
    queryKey: incidentKeys.detail(id || ''),
    queryFn: () => fetchIncident(id!),
    enabled: Boolean(id),
  });

  if (isLoading) {
    return (
      <div className="incident-detail-page">
        <StatePanel
          state="loading"
          title="Đang tải chi tiết sự cố"
          description="Đang lấy thông tin sự cố và các cảnh báo liên quan."
        />
      </div>
    );
  }

  if (error || !incident) {
    return (
      <div className="incident-detail-page">
        <StatePanel
          state="error"
          title="Không tìm thấy sự cố"
          description={(error as Error)?.message || 'Sự cố không tồn tại hoặc đã bị xóa.'}
          action={
            <button type="button" className="button" onClick={() => refetch()}>
              Thử lại
            </button>
          }
        />
      </div>
    );
  }

  return (
    <div className="incident-detail-page">
      {/* 1. Header & Breadcrumb */}
      <nav className="incident-breadcrumb" aria-label="Đường dẫn">
        <Link to="/">Sự cố</Link>
        <ChevronRight size={14} />
        <span className="mono">{incident.id}</span>
      </nav>

      <PageHeader
        eyebrow="Chi tiết sự cố"
        title={incident.title}
        description={`Mã sự cố: ${incident.id} · Quy tắc: ${incident.correlation_rule_label}`}
        actions={
          <button
            type="button"
            className="button button-icon"
            onClick={() => refetch()}
            disabled={isFetching}
            aria-label="Làm mới sự cố"
          >
            <RotateCw size={15} className={isFetching ? 'is-spinning' : ''} />
          </button>
        }
      />

      <div className="incident-meta-bar">
        <StatusBadge tone={statusTone(incident.status)}>
          {statusLabel(incident.status)}
        </StatusBadge>
        <StatusBadge tone={severityTone(incident.current_severity)}>
          {severityLabel(incident.current_severity)}
        </StatusBadge>
        <span className="incident-meta-time">
          Bắt đầu: <b className="mono">{formatTimestamp(incident.opened_at)}</b>
        </span>
        <span className="incident-meta-time">
          Hoạt động gần nhất:{' '}
          <b className="mono">{formatTimestamp(incident.last_operational_activity_at)}</b>
          {incident.activity_time_estimated && (
            <span className="incident-estimated-tag">Thời điểm gần nhất (ước tính)</span>
          )}
        </span>
      </div>

      <div className="incident-detail-layout">
        <div className="incident-detail-main">
          {/* 2. Đối tượng & Nhóm cảnh báo */}
          <section className="panel" aria-labelledby="incident-subject-title">
            <div className="panel-header">
              <div className="panel-title">
                <Server size={16} />
                <h3 id="incident-subject-title">Đối tượng vận hành & Quy tắc gom nhóm</h3>
              </div>
            </div>
            <div className="panel-body section-stack">
              <div className="incident-subject-summary">
                <div className="incident-info-row">
                  <span className="incident-info-label">Đối tượng chính:</span>
                  <span className="incident-subject-value">
                    {incident.primary_subject.kind === 'application' && incident.primary_subject.id ? (
                      <Link to={`/targets/${incident.primary_subject.id}`} className="incident-subject-link">
                        {incident.primary_subject.display_name}
                      </Link>
                    ) : (
                      <span className="muted-italics">
                        {incident.primary_subject.display_name || 'chưa xác định đối tượng'}
                      </span>
                    )}
                  </span>
                </div>

                <div className="incident-info-row">
                  <span className="incident-info-label">Phạm vi ảnh hưởng:</span>
                  <span className="incident-impact-note muted-italics">
                    chưa xác định phạm vi ảnh hưởng
                  </span>
                </div>

                <div className="incident-info-row">
                  <span className="incident-info-label">Quy tắc gom nhóm:</span>
                  <span>{incident.correlation_rule_label}</span>
                </div>

                <div className="incident-info-row">
                  <span className="incident-info-label">Khóa tương quan:</span>
                  <code className="mono">{incident.correlation_key}</code>
                </div>
              </div>
            </div>
          </section>

          {/* 3. Tiến trình điều tra & Danh sách cảnh báo với RCA theo từng alert */}
          <section className="panel" aria-labelledby="grouped-alerts-title">
            <div className="panel-header">
              <div className="panel-title">
                <Layers size={16} />
                <h3 id="grouped-alerts-title">
                  Cảnh báo đính kèm ({incident.alerts.length})
                </h3>
              </div>
            </div>
            <div className="panel-body">
              {incident.alerts.length === 0 ? (
                <p className="muted">Không có cảnh báo nào đính kèm với sự cố này.</p>
              ) : (
                <div className="table-scroll">
                  <table className="incident-alerts-table">
                    <thead>
                      <tr>
                        <th>Cảnh báo</th>
                        <th>Dịch vụ</th>
                        <th>Mức độ</th>
                        <th>Trạng thái</th>
                        <th>Bắt đầu</th>
                        <th>Phân tích RCA</th>
                        <th>Thao tác</th>
                      </tr>
                    </thead>
                    <tbody>
                      {incident.alerts.map((alert) => (
                        <tr key={alert.id} className="incident-alert-row">
                          <td className="incident-alert-name-cell">
                            <Link
                              to={`/alerts/${alert.id}`}
                              className="incident-alert-link"
                              title={alert.alert_name}
                            >
                              {alert.alert_name}
                            </Link>
                            <span className="mono fingerprint-sub">{alert.fingerprint}</span>
                          </td>
                          <td>
                            <span className="service-tag">{alert.service}</span>
                          </td>
                          <td>
                            <StatusBadge
                              tone={
                                alert.severity === 'critical'
                                  ? 'danger'
                                  : alert.severity === 'warning'
                                    ? 'warning'
                                    : 'info'
                              }
                            >
                              {alert.severity}
                            </StatusBadge>
                          </td>
                          <td>
                            <StatusBadge tone={alert.status === 'FIRING' ? 'danger' : 'success'}>
                              {alert.status === 'FIRING' ? 'Đang xảy ra' : 'Đã khôi phục'}
                            </StatusBadge>
                          </td>
                          <td className="mono font-sm">{formatTimestamp(alert.starts_at)}</td>
                          <td>
                            <StatusBadge tone={rcaStateTone(alert.latest_rca_state)}>
                              {rcaStateLabel(alert.latest_rca_state)}
                            </StatusBadge>
                          </td>
                          <td>
                            <Link
                              to={`/alerts/${alert.id}`}
                              className="incident-inspect-btn font-sm"
                              aria-label={`Xem chứng cứ cảnh báo ${alert.id}`}
                            >
                              <span>Xem chứng cứ</span>
                              <ExternalLink size={11} />
                            </Link>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          </section>
        </div>

        {/* 4. Cột bên: Phục hồi & ChatOps */}
        <aside className="incident-detail-sidebar">
          <section className="panel" aria-labelledby="recovery-section-title">
            <div className="panel-header">
              <div className="panel-title">
                {incident.status === 'CLOSED' ? (
                  <CheckCircle2 size={16} />
                ) : incident.status === 'RECOVERY_PENDING' ? (
                  <Clock size={16} />
                ) : (
                  <ShieldAlert size={16} />
                )}
                <h3 id="recovery-section-title">Trạng thái phục hồi</h3>
              </div>
            </div>
            <div className="panel-body section-stack">
              <div className="recovery-status-banner" data-status={incident.status}>
                <p>
                  {incident.status === 'OPEN' &&
                    'Sự cố đang diễn ra và cần sự can thiệp của kỹ sư vận hành.'}
                  {incident.status === 'RECOVERY_PENDING' &&
                    'Tất cả cảnh báo đã khôi phục. Đang trong giai đoạn theo dõi ổn định trước khi tự động đóng.'}
                  {incident.status === 'CLOSED' && 'Sự cố đã được đóng và khôi phục hoàn toàn.'}
                </p>
                {incident.recovery_close_after && incident.status === 'RECOVERY_PENDING' && (
                  <div className="recovery-countdown">
                    Dự kiến đóng lúc: <b className="mono">{formatTimestamp(incident.recovery_close_after)}</b>
                  </div>
                )}
              </div>

              <div className="chatops-actions">
                {incident.session_id && incident.alerts.length > 0 ? (
                  <div className="chatops-linked-session">
                    <p className="font-sm muted">Trao đổi với Agent cạnh sơ đồ điều tra:</p>
                    <Link
                      to={`/alerts/${incident.alerts[0].id}`}
                      className="button button-primary width-full"
                    >
                      <MessageSquareText size={14} />
                      <span>Mở workspace điều tra</span>
                    </Link>
                  </div>
                ) : (
                  <p className="font-sm muted">Chưa có phiên trợ lý AI liên kết.</p>
                )}
              </div>
            </div>
          </section>

          <section className="panel" aria-labelledby="quick-nav-title">
            <div className="panel-header">
              <div className="panel-title">
                <BellRing size={16} />
                <h3 id="quick-nav-title">Liên kết quan sát</h3>
              </div>
            </div>
            <div className="panel-body section-stack">
              <Link to="/alerts" className="button button-ghost width-full">
                <span>Xem tất cả cảnh báo thô</span>
              </Link>
              {incident.primary_subject.kind === 'application' && incident.primary_subject.id && (
                <Link
                  to={`/targets/${incident.primary_subject.id}`}
                  className="button button-ghost width-full"
                >
                  <span>Mục tiêu vận hành ({incident.primary_subject.display_name})</span>
                </Link>
              )}
            </div>
          </section>
        </aside>
      </div>
    </div>
  );
};

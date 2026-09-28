import React from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, useParams } from 'react-router-dom';
import { RotateCw, Server } from 'lucide-react';
import { fetchAlertDetail, reanalyzeAlert } from '../../api/client';
import { Evidence } from '../../api/types';
import { PageHeader } from '../../components/PageHeader';
import { StatePanel } from '../../components/StatePanel';
import { StatusBadge } from '../../components/StatusBadge';
import { NotificationStatus } from './NotificationStatus';
import { RcaResult } from './RcaResult';
import { IncidentMetricsViewer } from './IncidentMetricsViewer';
import { IncidentChatPanel } from './IncidentChatPanel';
import { alertStatusLabel, severityLabel } from './presentation';
import './alerts.css';

const statusTone = (status: string) => (status === 'FIRING' ? 'danger' : 'success');
const severityTone = (severity: string) =>
  severity === 'critical' ? 'danger' : severity === 'warning' ? 'warning' : 'info';

function evidenceCoverage(evidences?: Evidence[]) {
  if (!evidences?.length) return [];
  const counts = new Map<string, number>();
  for (const item of evidences) {
    const type = item.type.toUpperCase();
    counts.set(type, (counts.get(type) ?? 0) + 1);
  }
  return Array.from(counts.entries());
}

export const AlertDetailPage: React.FC = () => {
  const { id } = useParams<{ id: string }>();
  const queryClient = useQueryClient();
  const { data: alert, isLoading, error, refetch, isFetching } = useQuery({
    queryKey: ['alert', id],
    queryFn: () => (id ? fetchAlertDetail(id) : Promise.reject(new Error('No alert ID'))),
    enabled: Boolean(id),
    refetchInterval: (query) =>
      ['QUEUED', 'COLLECTING_CONTEXT', 'ANALYZING'].includes(query.state.data?.latest_rca?.state ?? '')
        ? 3000
        : false,
  });

  const reanalyzeMutation = useMutation({
    mutationFn: () => (id ? reanalyzeAlert(id) : Promise.reject(new Error('No alert ID'))),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['alert', id] });
      refetch();
    },
  });

  if (isLoading) {
    return (
      <StatePanel
        state="loading"
        title="Đang dựng hồ sơ sự cố"
        description="Đang đồng bộ cảnh báo, RCA và trạng thái thông báo."
      />
    );
  }

  if (error || !alert) {
    return (
      <StatePanel
        state="error"
        title="Lỗi tải chi tiết sự cố"
        description={(error as Error)?.message || 'Không tìm thấy sự cố'}
        action={
          <button type="button" className="button" onClick={() => refetch()}>
            Thử lại
          </button>
        }
      />
    );
  }

  const isBenchmark = Boolean(alert.labels.benchmark_suite || alert.alert_name.startsWith('AIOpsLab'));
  const rcaState = alert.latest_rca?.state;
  const isAnalyzing = ['QUEUED', 'COLLECTING_CONTEXT', 'ANALYZING'].includes(rcaState ?? '');
  const missingData = alert.latest_rca?.report?.missing_data ?? [];
  const coverage = evidenceCoverage(alert.latest_rca?.evidences);

  return (
    <div className="investigation-page">
      <nav className="investigation-breadcrumb" aria-label="Đường dẫn">
        <Link to="/">Sự cố</Link>
        <span aria-hidden="true">/</span>
        <span>{alert.alert_name}</span>
      </nav>

      <PageHeader
        eyebrow="Điều tra"
        title={alert.alert_name}
        actions={
          <button type="button" className="button" onClick={() => refetch()} disabled={isFetching}>
            <RotateCw size={14} className={isFetching ? 'is-spinning' : ''} />
            Làm mới
          </button>
        }
      />

      <div className="incident-meta-line">
        <StatusBadge tone={statusTone(alert.status)}>{alertStatusLabel(alert.status)}</StatusBadge>
        <StatusBadge tone={severityTone(alert.severity)}>{severityLabel(alert.severity)}</StatusBadge>
        {isBenchmark && <StatusBadge tone="info">Mô phỏng · AIOpsLAB</StatusBadge>}
        <span>
          Dịch vụ <b className="mono">{alert.service}</b>
        </span>
        <span>
          Fingerprint <b className="mono">{alert.fingerprint}</b>
        </span>
      </div>

      <div className={`investigation-workspace investigation-grid ${alert.incident ? 'has-chat-panel' : ''}`}>
        <section className="investigation-context" aria-label="Bối cảnh sự cố">
          <section className="panel" aria-labelledby="incident-info-title">
            <div className="panel-header">
              <div className="panel-title">
                <Server size={16} />
                <h3 id="incident-info-title">Hồ sơ sự cố</h3>
              </div>
            </div>
            <div className="panel-body section-stack">
              <dl className="meta-list">
                <div className="meta-row">
                  <dt>Dịch vụ</dt>
                  <dd className="mono">{alert.service}</dd>
                </div>
                <div className="meta-row">
                  <dt>Bắt đầu</dt>
                  <dd>{new Date(alert.starts_at).toLocaleString()}</dd>
                </div>
                {alert.ends_at && (
                  <div className="meta-row">
                    <dt>Khắc phục</dt>
                    <dd>{new Date(alert.ends_at).toLocaleString()}</dd>
                  </div>
                )}
                <div className="meta-row">
                  <dt>Tiếp nhận</dt>
                  <dd>{new Date(alert.received_at).toLocaleString()}</dd>
                </div>
                {alert.incident && (
                  <div className="meta-row">
                    <dt>Sự cố liên quan</dt>
                    <dd>
                      <Link to={`/incidents/${alert.incident.id}`} className="incident-link mono">
                        {alert.incident.id}
                      </Link>
                    </dd>
                  </div>
                )}
              </dl>
              {(alert.annotations.summary || alert.annotations.runbook_hint) && (
                <div className="annotation-list">
                  {alert.annotations.summary && (
                    <div className="annotation">
                      <b>Tóm tắt cảnh báo</b>
                      <span>{alert.annotations.summary}</span>
                    </div>
                  )}
                  {alert.annotations.runbook_hint && (
                    <div className="annotation">
                      <b>Runbook gợi ý</b>
                      <span className="mono">{alert.annotations.runbook_hint}</span>
                    </div>
                  )}
                </div>
              )}
            </div>
          </section>

          <section className="panel" aria-labelledby="evidence-coverage-title">
            <div className="panel-header">
              <div className="panel-title">
                <h3 id="evidence-coverage-title">Phủ chứng cứ</h3>
              </div>
            </div>
            <div className="panel-body">
              {coverage.length === 0 ? (
                <p className="muted">Chưa có chứng cứ cho lần phân tích này.</p>
              ) : (
                <ul className="coverage-list">
                  {coverage.map(([type, count]) => (
                    <li key={type}>
                      <span className="mono">{type}</span>
                      <span>{count}</span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </section>

          {missingData.length > 0 && (
            <section className="panel" aria-labelledby="missing-data-title">
              <div className="panel-header">
                <div className="panel-title">
                  <h3 id="missing-data-title">Dữ liệu còn thiếu</h3>
                </div>
              </div>
              <div className="panel-body">
                <ul className="missing-data-list">
                  {missingData.map((item) => (
                    <li key={item}>{item}</li>
                  ))}
                </ul>
              </div>
            </section>
          )}

          <NotificationStatus notifications={alert.notifications} />

          <section className="panel" aria-labelledby="run-controls-title">
            <div className="panel-header">
              <div className="panel-title">
                <h3 id="run-controls-title">Điều khiển phân tích</h3>
              </div>
            </div>
            <div className="panel-body">
              <button
                type="button"
                className="button"
                onClick={() => reanalyzeMutation.mutate()}
                disabled={reanalyzeMutation.isPending || isAnalyzing}
              >
                <RotateCw size={14} className={reanalyzeMutation.isPending ? 'is-spinning' : ''} />
                {reanalyzeMutation.isPending ? 'Đang khởi chạy…' : 'Phân tích lại'}
              </button>
            </div>
          </section>

          <IncidentMetricsViewer
            service={alert.service}
            startsAt={alert.starts_at}
            endsAt={alert.ends_at}
          />
        </section>

        <div className="investigation-main">
          <RcaResult
            rcaRun={alert.latest_rca}
            onReanalyze={() => reanalyzeMutation.mutate()}
            isReanalyzing={reanalyzeMutation.isPending}
          />
        </div>

        {alert.incident && (
          <div className="investigation-chat-column">
            <IncidentChatPanel incident={alert.incident} />
          </div>
        )}
      </div>
    </div>
  );
};

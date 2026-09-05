import React from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, useParams } from 'react-router-dom';
import { AlertTriangle, ArrowLeft, RotateCw, Server } from 'lucide-react';
import { fetchAlertDetail, reanalyzeAlert } from '../../api/client';
import { useEventStream } from '../../api/sse';
import { NotificationStatus } from './NotificationStatus';
import { RcaResult } from './RcaResult';
import { IncidentMetricsViewer } from './IncidentMetricsViewer';
import { alertStatusLabel, severityLabel } from './presentation';

export const AlertDetailPage: React.FC = () => {
  const { id } = useParams<{ id: string }>();
  const queryClient = useQueryClient();
  const { data: alert, isLoading, error, refetch, isFetching } = useQuery({
    queryKey: ['alert', id],
    queryFn: () => id ? fetchAlertDetail(id) : Promise.reject(new Error('No alert ID')),
    enabled: Boolean(id),
    refetchInterval: (query) => ['QUEUED', 'COLLECTING_CONTEXT', 'ANALYZING'].includes(query.state.data?.latest_rca?.state ?? '') ? 3000 : false,
  });

  useEventStream(['alert', 'rca', 'notification'], () => refetch());
  const reanalyzeMutation = useMutation({
    mutationFn: () => id ? reanalyzeAlert(id) : Promise.reject(new Error('No alert ID')),
    onSuccess: () => { queryClient.invalidateQueries({ queryKey: ['alert', id] }); refetch(); },
  });

  if (isLoading) return <div className="state-panel"><RotateCw size={22} className="is-spinning" /><strong>Đang dựng hồ sơ sự cố</strong><p>Đang đồng bộ cảnh báo, RCA và trạng thái thông báo.</p></div>;
  if (error || !alert) return <div className="error-panel" role="alert"><AlertTriangle size={18} /><span>Lỗi tải chi tiết sự cố: {(error as Error)?.message || 'Không tìm thấy sự cố'}</span></div>;

  const tone = alert.status === 'FIRING' ? 'danger' : 'success';
  const severityTone = alert.severity === 'critical' ? 'danger' : alert.severity === 'warning' ? 'warning' : 'info';
  const signal = alert.severity === 'critical' ? 'var(--danger)' : alert.severity === 'warning' ? 'var(--warning)' : 'var(--info)';
  const isBenchmark = Boolean(alert.labels.benchmark_suite || alert.alert_name.startsWith('AIOpsLab'));

  return <>
    <nav className="detail-nav" aria-label="Điều hướng sự cố"><Link className="button button-ghost" to="/"><ArrowLeft size={14} />Danh sách sự cố</Link></nav>

    <section className="incident-header" style={{ '--signal': signal } as React.CSSProperties}>
      <div>
        <p className="eyebrow">Incident / {alert.environment}</p>
        <h2>{alert.alert_name}</h2>
        <div className="incident-meta-line">
          <span className="badge badge-dot" data-tone={tone}>{alertStatusLabel(alert.status)}</span>
          <span className="badge badge-square" data-tone={severityTone}>{severityLabel(alert.severity)}</span>
          {isBenchmark && <span className="badge badge-square" data-tone="info">Mô phỏng · AIOpsLAB</span>}
          <span>Dịch vụ <b className="mono">{alert.service}</b></span>
          <span>Fingerprint <b className="mono">{alert.fingerprint}</b></span>
        </div>
      </div>
      <button className="button" onClick={() => refetch()} disabled={isFetching}><RotateCw size={14} className={isFetching ? 'is-spinning' : ''} />Làm mới</button>
    </section>

    <div className="detail-grid">
      <div className="detail-main-stack">
        <IncidentMetricsViewer
          service={alert.service}
          startsAt={alert.starts_at}
          endsAt={alert.ends_at}
        />
        <RcaResult rcaRun={alert.latest_rca} onReanalyze={() => reanalyzeMutation.mutate()} isReanalyzing={reanalyzeMutation.isPending} />
      </div>
      <aside className="side-rail" aria-label="Thông tin hỗ trợ">
        <NotificationStatus notifications={alert.notifications} />
        <section className="panel" aria-labelledby="incident-info-title">
          <div className="panel-header"><div className="panel-title"><Server size={16} /><h3 id="incident-info-title">Hồ sơ sự cố</h3></div></div>
          <div className="panel-body section-stack">
            <dl className="meta-list">
              <div className="meta-row"><dt>Bắt đầu</dt><dd>{new Date(alert.starts_at).toLocaleString()}</dd></div>
              {alert.ends_at && <div className="meta-row"><dt>Khắc phục</dt><dd>{new Date(alert.ends_at).toLocaleString()}</dd></div>}
              <div className="meta-row"><dt>Tiếp nhận</dt><dd>{new Date(alert.received_at).toLocaleString()}</dd></div>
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
      </aside>
    </div>
  </>;
};

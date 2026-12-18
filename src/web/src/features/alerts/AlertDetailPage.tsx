import React from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, useParams } from 'react-router-dom';
import { RotateCw, Sparkles } from 'lucide-react';
import { fetchAlertDetail, reanalyzeAlert } from '../../api/client';
import { RcaRun } from '../../api/types';
import { PageHeader } from '../../components/PageHeader';
import { StatePanel } from '../../components/StatePanel';
import { StatusBadge } from '../../components/StatusBadge';
import { InvestigationWorkspace } from '../investigation/InvestigationWorkspace';
import { runPhase } from '../investigation/model';
import type { RunPhase } from '../investigation/model';
import { useRcaTrace } from './useRcaTrace';
import { alertStatusLabel, severityLabel } from './presentation';
import './alerts.css';

const statusTone = (status: string) => (status === 'FIRING' ? 'danger' : 'success');
const severityTone = (severity: string) =>
  severity === 'critical' ? 'danger' : severity === 'warning' ? 'warning' : 'info';

const RUN_LABEL: Record<RunPhase, string> = {
  none: 'Chưa phân tích',
  running: 'Đang điều tra',
  completed: 'Có kết luận',
  insufficient: 'Thiếu dữ liệu',
  failed: 'Thất bại',
};

function formatDuration(run?: RcaRun) {
  if (!run?.completed_at) return null;
  const seconds = Math.max(0, Math.round((new Date(run.completed_at).getTime() - new Date(run.started_at).getTime()) / 1000));
  if (!Number.isFinite(seconds)) return null;
  return seconds < 90 ? `${seconds} giây` : `${Math.round(seconds / 60)} phút`;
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

  const run = alert?.latest_rca;
  const phase = runPhase(run);
  const { data: liveTrace } = useRcaTrace(run?.id, phase === 'running');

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
  const duration = formatDuration(run);

  return (
    <div className="investigation-page investigation-page-split">
      <nav className="investigation-breadcrumb" aria-label="Đường dẫn">
        <Link to="/">Sự cố</Link>
        {alert.incident && (
          <>
            <span aria-hidden="true">/</span>
            <Link to={`/incidents/${alert.incident.id}`} className="mono">{alert.incident.id}</Link>
          </>
        )}
        <span aria-hidden="true">/</span>
        <span>{alert.alert_name}</span>
      </nav>

      <div className="inv-run-line">
        <span className="inv-run-pill" data-phase={phase}>
          {phase === 'running' ? <Sparkles size={12} className="is-pulse" aria-hidden="true" /> : null}
          {RUN_LABEL[phase]}
        </span>
        {run ? <span>Bắt đầu {new Date(run.started_at).toLocaleString()}</span> : null}
        {duration ? <span>Hoàn tất sau {duration}</span> : null}
      </div>

      <PageHeader
        title={alert.alert_name}
        actions={
          <>
            <button type="button" className="button" onClick={() => refetch()} disabled={isFetching}>
              <RotateCw size={14} className={isFetching ? 'is-spinning' : ''} />
              Làm mới
            </button>
            <button
              type="button"
              className="button"
              onClick={() => reanalyzeMutation.mutate()}
              disabled={reanalyzeMutation.isPending || phase === 'running'}
            >
              <Sparkles size={14} />
              {reanalyzeMutation.isPending ? 'Đang khởi chạy…' : 'Phân tích lại'}
            </button>
          </>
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

      <InvestigationWorkspace
        alert={alert}
        run={run}
        liveTrace={liveTrace}
        onReanalyze={() => reanalyzeMutation.mutate()}
        isReanalyzing={reanalyzeMutation.isPending}
      />
    </div>
  );
};

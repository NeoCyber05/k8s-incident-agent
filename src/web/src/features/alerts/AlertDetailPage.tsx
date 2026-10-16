import React, { useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, useParams } from 'react-router-dom';
import { FileText, Maximize2, MessageSquare, Minimize2, RotateCw, Server, Sparkles } from 'lucide-react';
import { fetchAlertDetail, reanalyzeAlert } from '../../api/client';
import { Evidence, RcaRun } from '../../api/types';
import { PageHeader } from '../../components/PageHeader';
import { StatePanel } from '../../components/StatePanel';
import { StatusBadge } from '../../components/StatusBadge';
import { InvestigationCanvas } from '../investigation/InvestigationCanvas';
import { SplitPane } from '../investigation/SplitPane';
import { runPhase } from '../investigation/model';
import type { RunPhase } from '../investigation/model';
import { NotificationStatus } from './NotificationStatus';
import { RcaResult } from './RcaResult';
import { IncidentMetricsViewer } from './IncidentMetricsViewer';
import { IncidentChatPanel } from './IncidentChatPanel';
import type { ChatDraft } from './IncidentChatPanel';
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

type LeftTab = 'chat' | 'report' | 'context';

function evidenceCoverage(evidences?: Evidence[]) {
  if (!evidences?.length) return [];
  const counts = new Map<string, number>();
  for (const item of evidences) {
    const type = item.type.toUpperCase();
    counts.set(type, (counts.get(type) ?? 0) + 1);
  }
  return Array.from(counts.entries());
}

function formatDuration(run?: RcaRun) {
  if (!run?.completed_at) return null;
  const seconds = Math.max(0, Math.round((new Date(run.completed_at).getTime() - new Date(run.started_at).getTime()) / 1000));
  if (!Number.isFinite(seconds)) return null;
  return seconds < 90 ? `${seconds} giây` : `${Math.round(seconds / 60)} phút`;
}

function relatedServices(service: string, run?: RcaRun) {
  const names = new Set<string>([service]);
  for (const item of run?.report?.hypotheses ?? []) if (item.service) names.add(item.service);
  for (const cause of run?.report?.root_causes ?? []) {
    if (cause.service) names.add(cause.service);
    for (const link of cause.causal_chain ?? []) {
      names.add(link.from_node);
      names.add(link.to_node);
    }
  }
  return Array.from(names).filter(Boolean).sort();
}

export const AlertDetailPage: React.FC = () => {
  const { id } = useParams<{ id: string }>();
  const queryClient = useQueryClient();
  const [tab, setTab] = useState<LeftTab | null>(null);
  const [draft, setDraft] = useState<ChatDraft | null>(null);
  const [expanded, setExpanded] = useState(false);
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
  const services = useMemo(() => (alert ? relatedServices(alert.service, run) : []), [alert, run]);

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
  const missingData = run?.report?.missing_data ?? [];
  const coverage = evidenceCoverage(run?.evidences);
  const duration = formatDuration(run);
  const activeTab: LeftTab = tab ?? (alert.incident ? 'chat' : 'report');
  const tabs: { id: LeftTab; label: string; icon: React.ReactNode }[] = [
    ...(alert.incident ? [{ id: 'chat' as const, label: 'Trao đổi', icon: <MessageSquare size={14} /> }] : []),
    { id: 'report', label: 'Báo cáo RCA', icon: <FileText size={14} /> },
    { id: 'context', label: 'Bối cảnh', icon: <Server size={14} /> },
  ];

  const ask = alert.incident
    ? (prompt: string) => {
        setDraft({ text: prompt, nonce: Date.now() });
        setTab('chat');
        setExpanded(false);
      }
    : undefined;

  const contextPanel = (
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

      <IncidentMetricsViewer service={alert.service} startsAt={alert.starts_at} endsAt={alert.ends_at} />
    </section>
  );

  const leftPane = (
    <div className="inv-left">
      <div className="inv-tabs" role="tablist" aria-label="Khung điều tra">
        {tabs.map((item) => (
          <button
            key={item.id}
            type="button"
            role="tab"
            id={`inv-tab-${item.id}`}
            aria-selected={activeTab === item.id}
            aria-controls={`inv-tabpanel-${item.id}`}
            className="inv-tab"
            onClick={() => setTab(item.id)}
          >
            {item.icon}
            {item.label}
          </button>
        ))}
        <button
          type="button"
          className="inv-tabs-expand"
          aria-pressed={expanded}
          aria-label={expanded ? 'Thu gọn, hiện sơ đồ điều tra' : 'Mở rộng khung, ẩn sơ đồ điều tra'}
          title={expanded ? 'Thu gọn' : 'Mở rộng'}
          onClick={() => setExpanded((value) => !value)}
        >
          {expanded ? <Minimize2 size={14} /> : <Maximize2 size={14} />}
        </button>
      </div>
      {/* Panels stay mounted so an in-flight chat stream survives tab switches. */}
      {alert.incident ? (
        <div
          className="inv-tabpanel inv-tabpanel-chat"
          role="tabpanel"
          id="inv-tabpanel-chat"
          aria-labelledby="inv-tab-chat"
          hidden={activeTab !== 'chat'}
        >
          <IncidentChatPanel
            incident={alert.incident}
            draft={draft}
            analysisRunning={phase === 'running'}
            services={services}
          />
        </div>
      ) : null}
      <div
        className="inv-tabpanel"
        role="tabpanel"
        id="inv-tabpanel-report"
        aria-labelledby="inv-tab-report"
        hidden={activeTab !== 'report'}
      >
        <RcaResult rcaRun={run} onReanalyze={() => reanalyzeMutation.mutate()} isReanalyzing={reanalyzeMutation.isPending} />
      </div>
      <div
        className="inv-tabpanel"
        role="tabpanel"
        id="inv-tabpanel-context"
        aria-labelledby="inv-tab-context"
        hidden={activeTab !== 'context'}
      >
        {contextPanel}
      </div>
    </div>
  );

  return (
    <div className="investigation-page investigation-page-split">
      <nav className="investigation-breadcrumb" aria-label="Đường dẫn">
        <Link to="/">Sự cố</Link>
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

      <SplitPane
        left={leftPane}
        right={<InvestigationCanvas alert={alert} run={run} liveTrace={liveTrace} onAsk={ask} />}
        leftOnly={expanded}
      />
    </div>
  );
};

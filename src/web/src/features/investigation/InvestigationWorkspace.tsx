import React, { useMemo, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  Activity,
  ArrowUpRight,
  FileText,
  Layers,
  Maximize2,
  MessageSquare,
  Minimize2,
  Network,
  Server,
} from 'lucide-react';
import type { AlertDetail, Evidence, RcaRun, TraceEvent } from '../../api/types';
import { IncidentChatPanel, type ChatDraft } from '../alerts/IncidentChatPanel';
import { IncidentMetricsViewer } from '../alerts/IncidentMetricsViewer';
import { NotificationStatus } from '../alerts/NotificationStatus';
import { RcaResult } from '../alerts/RcaResult';
import { EventsOverlayTimeline } from '../k8s/EventsOverlayTimeline';
import { TraceWaterfall } from '../k8s/TraceWaterfall';
import { InvestigationCanvas } from './InvestigationCanvas';
import { SplitPane } from './SplitPane';
import { deriveInvestigation, runPhase, type InvestigationSelection } from './model';
import { InvestigationTrail } from './InvestigationTrail';
import '../k8s/k8s.css';

type LeftTab = 'chat' | 'report' | 'telemetry' | 'context';

function evidenceCoverage(evidences?: Evidence[]) {
  if (!evidences?.length) return [];
  const counts = new Map<string, number>();
  for (const item of evidences) {
    const type = item.type.toUpperCase();
    counts.set(type, (counts.get(type) ?? 0) + 1);
  }
  return Array.from(counts.entries());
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

export interface InvestigationWorkspaceProps {
  alert: AlertDetail;
  run?: RcaRun;
  liveTrace?: TraceEvent[];
  onReanalyze?: () => void;
  isReanalyzing?: boolean;
  hideIncidentLink?: boolean;
}

export const InvestigationWorkspace: React.FC<InvestigationWorkspaceProps> = ({
  alert,
  run,
  liveTrace,
  onReanalyze,
  isReanalyzing = false,
  hideIncidentLink = false,
}) => {
  const [tab, setTab] = useState<LeftTab | null>(null);
  const [draft, setDraft] = useState<ChatDraft | null>(null);
  const [expanded, setExpanded] = useState(false);
  const [focus, setFocus] = useState<{ selection: InvestigationSelection; nonce: number } | null>(null);
  const [linkedNodeId, setLinkedNodeId] = useState<string | null>(null);
  const model = useMemo(() => deriveInvestigation(run, liveTrace), [run, liveTrace]);
  const trail = (
    <InvestigationTrail
      model={model}
      run={run}
      sessionId={alert.incident?.session_id}
      onHover={setLinkedNodeId}
      onFocus={(selection) => { setExpanded(false); setFocus({ selection, nonce: Date.now() }); }}
    />
  );
  const tabRefs = useRef<(HTMLButtonElement | null)[]>([]);

  const phase = runPhase(run);
  const services = useMemo(() => relatedServices(alert.service, run), [alert.service, run]);
  const missingData = run?.report?.missing_data ?? [];
  const coverage = evidenceCoverage(run?.evidences);
  const namespace = alert.labels?.namespace || undefined;

  const activeTab: LeftTab = tab ?? (alert.incident ? 'chat' : 'report');
  const tabs: { id: LeftTab; label: string; icon: React.ReactNode }[] = [
    ...(alert.incident ? [{ id: 'chat' as const, label: 'Trao đổi', icon: <MessageSquare size={14} /> }] : []),
    { id: 'report', label: 'Báo cáo RCA', icon: <FileText size={14} /> },
    { id: 'telemetry', label: 'Telemetry K8s', icon: <Activity size={14} /> },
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
            {namespace && (
              <div className="meta-row">
                <dt>Namespace</dt>
                <dd className="mono">{namespace}</dd>
              </div>
            )}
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
            {alert.incident && !hideIncidentLink && (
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

  const telemetryPanel = (
    <section className="investigation-k8s-telemetry" aria-label="Telemetry Kubernetes cho cảnh báo">
      <div className="inv-k8s-quickbar">
        <span className="mono inv-k8s-scope">
          {namespace ? `${namespace} / ` : ''}
          {alert.service}
        </span>
        <div className="inv-k8s-quicklinks">
          <Link
            className="button"
            to={`/workloads?${new URLSearchParams({
              ...(namespace ? { namespace } : {}),
              search: alert.service,
            }).toString()}`}
          >
            <Layers size={13} aria-hidden="true" />
            Workloads &amp; Logs
            <ArrowUpRight size={12} aria-hidden="true" />
          </Link>
          <Link
            className="button"
            to={`/cloud-topology?service=${encodeURIComponent(alert.service)}`}
          >
            <Network size={13} aria-hidden="true" />
            Topology
            <ArrowUpRight size={12} aria-hidden="true" />
          </Link>
        </div>
      </div>

      <EventsOverlayTimeline
        namespace={namespace}
        involvedName={alert.service}
        windowMinutes={60}
        refreshInterval={0}
      />

      <TraceWaterfall
        namespace={namespace}
        initialService={alert.service}
        durationMinutes={30}
        refreshInterval={0}
      />
    </section>
  );

  const leftPane = (
    <div className="inv-left">
      <div className="inv-tabs" role="tablist" aria-label="Khung điều tra">
        {tabs.map((item, idx) => (
          <button
            key={item.id}
            ref={(el) => {
              tabRefs.current[idx] = el;
            }}
            type="button"
            role="tab"
            id={`inv-tab-${item.id}`}
            aria-selected={activeTab === item.id}
            aria-controls={`inv-tabpanel-${item.id}`}
            tabIndex={activeTab === item.id ? 0 : -1}
            className="inv-tab"
            onClick={() => setTab(item.id)}
            onKeyDown={(e) => {
              if (['ArrowRight', 'ArrowLeft', 'Home', 'End'].includes(e.key)) {
                e.preventDefault();
                const next =
                  e.key === 'Home'
                    ? 0
                    : e.key === 'End'
                      ? tabs.length - 1
                      : (idx + (e.key === 'ArrowRight' ? 1 : tabs.length - 1)) % tabs.length;
                setTab(tabs[next].id);
                tabRefs.current[next]?.focus();
              }
            }}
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
            lead={trail}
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
        <RcaResult
          rcaRun={run}
          onReanalyze={onReanalyze}
          isReanalyzing={isReanalyzing}
        />
      </div>

      <div
        className="inv-tabpanel"
        role="tabpanel"
        id="inv-tabpanel-telemetry"
        aria-labelledby="inv-tab-telemetry"
        hidden={activeTab !== 'telemetry'}
      >
        {activeTab === 'telemetry' ? telemetryPanel : null}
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
    <SplitPane
      left={leftPane}
      right={<InvestigationCanvas alert={alert} run={run} liveTrace={liveTrace} onAsk={ask} focus={focus} linkedNodeId={linkedNodeId} />}
      leftOnly={expanded}
    />
  );
};

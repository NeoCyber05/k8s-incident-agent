import React, { useState } from 'react';
import { Check, Clipboard, FileCode2, X } from 'lucide-react';
import { Evidence, RcaRun, SuggestedAction } from '../../api/types';
import { StatePanel } from '../../components/StatePanel';
import { StatusBadge } from '../../components/StatusBadge';
import { AgentTraceView } from './AgentTraceView';
import { IncidentLogViewer } from './IncidentLogViewer';
import { useRcaTrace } from './useRcaTrace';
import { ModelExecutionInfo } from '../llm/ModelExecutionInfo';
import './alerts.css';

interface Props { rcaRun?: RcaRun; onReanalyze?: () => void; isReanalyzing?: boolean; }

const stateTone = (state: RcaRun['state']) =>
  state === 'COMPLETED' ? 'success' : state === 'FAILED' ? 'danger' : state === 'INSUFFICIENT_DATA' ? 'warning' : 'info';

const stateLabel = (state: RcaRun['state']) =>
  ({
    QUEUED: 'Đang chờ',
    COLLECTING_CONTEXT: 'Đang thu thập',
    ANALYZING: 'Đang phân tích',
    COMPLETED: 'Hoàn tất',
    FAILED: 'Thất bại',
    INSUFFICIENT_DATA: 'Thiếu dữ liệu',
  }[state]);

const riskLabel = (risk: SuggestedAction['risk']) =>
  ({
    LOW: 'Rủi ro thấp',
    MEDIUM: 'Rủi ro trung bình',
    HIGH: 'Rủi ro cao',
  }[risk]);

export const RcaResult: React.FC<Props> = ({ rcaRun, onReanalyze, isReanalyzing }) => {
  const [selectedEvidence, setSelectedEvidence] = useState<Evidence | null>(null);
  const [copied, setCopied] = useState(false);

  const isRunning = Boolean(rcaRun && ['QUEUED', 'COLLECTING_CONTEXT', 'ANALYZING'].includes(rcaRun.state));
  const { data: liveTrace } = useRcaTrace(rcaRun?.id, isRunning);

  if (!rcaRun) {
    return (
      <StatePanel
        state="empty"
        title="Chưa có phân tích RCA"
        description="Pipeline chưa khởi tạo tiến trình phân tích tự động cho sự cố này."
      />
    );
  }

  const report = rcaRun.report;
  const copyEvidence = async () => {
    if (!selectedEvidence) return;
    await navigator.clipboard.writeText(selectedEvidence.redacted_excerpt);
    setCopied(true);
    window.setTimeout(() => setCopied(false), 1600);
  };

  const progressPanel = (() => {
    if (rcaRun.state === 'QUEUED') {
      return (
        <StatePanel
          state="loading"
          title="Đang chờ phân tích"
          description="Phân tích đang chờ worker tiếp nhận."
        />
      );
    }
    if (rcaRun.state === 'COLLECTING_CONTEXT') {
      return (
        <StatePanel
          state="loading"
          title="Đang thu thập ngữ cảnh"
          description="Đang truy vấn telemetry trong cửa sổ sự cố bằng PromQL và LogQL."
        />
      );
    }
    if (rcaRun.state === 'ANALYZING') {
      return (
        <StatePanel
          state="loading"
          title="Đang phân tích"
          description="Đã thu thập chứng cứ. LLM đang tổng hợp và phân tích nguyên nhân sự cố."
        />
      );
    }
    if (rcaRun.state === 'INSUFFICIENT_DATA') {
      const missing = report?.missing_data?.length
        ? `Nguồn còn thiếu: ${report.missing_data.join(' · ')}`
        : 'Không có đủ telemetry dị biệt để đưa ra kết luận đáng tin cậy.';
      return (
        <StatePanel
          state="insufficient"
          title="Dữ liệu chưa đủ"
          description={missing}
        />
      );
    }
    if (rcaRun.state === 'FAILED') {
      return (
        <StatePanel
          state="error"
          title="Phân tích thất bại"
          description={rcaRun.error_code || 'Pipeline suy luận gặp lỗi không xác định.'}
          action={
            onReanalyze ? (
              <button type="button" className="button" onClick={onReanalyze} disabled={isReanalyzing}>
                Thử lại
              </button>
            ) : undefined
          }
        />
      );
    }
    return null;
  })();

  const evidenceModal = selectedEvidence ? (
    <div
      className="modal-backdrop"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) setSelectedEvidence(null);
      }}
    >
      <section className="modal modal-sm" role="dialog" aria-modal="true" aria-labelledby="evidence-title">
        <header className="modal-header">
          <div className="panel-title">
            <FileCode2 size={17} />
            <div>
              <h4 id="evidence-title">Chứng cứ {selectedEvidence.id}</h4>
              <p>{selectedEvidence.type} · freshness {selectedEvidence.freshness}</p>
            </div>
          </div>
          <button
            type="button"
            className="button button-ghost button-icon"
            onClick={() => setSelectedEvidence(null)}
            aria-label="Đóng chứng cứ"
          >
            <X size={17} />
          </button>
        </header>
        <div className="modal-body">
          <dl className="meta-list">
            <div className="meta-row">
              <dt>Query template</dt>
              <dd className="mono">{selectedEvidence.query_template_id}</dd>
            </div>
            <div className="meta-row">
              <dt>Checksum</dt>
              <dd className="mono">{selectedEvidence.checksum}</dd>
            </div>
          </dl>
          <pre className="evidence-excerpt">{selectedEvidence.redacted_excerpt}</pre>
        </div>
        <footer className="modal-footer">
          <span className="subtle">Nội dung đã qua redaction.</span>
          <button type="button" className="button" onClick={copyEvidence}>
            {copied ? <Check size={14} /> : <Clipboard size={14} />}
            {copied ? 'Đã sao chép' : 'Sao chép excerpt'}
          </button>
        </footer>
      </section>
    </div>
  ) : null;

  if (!report || rcaRun.state !== 'COMPLETED') {
    return (
      <>
        <div className="rca-workspace">
          {progressPanel}
          {isRunning && liveTrace && liveTrace.length > 0 ? (
            <section className="investigation-activity" aria-label="Hoạt động Agent (trực tiếp)">
              <AgentTraceView traceEvents={liveTrace} evidences={rcaRun.evidences} />
            </section>
          ) : null}
        </div>
        {evidenceModal}
      </>
    );
  }

  return (
    <>
      <div className="rca-workspace">
        {progressPanel}
        <section className="investigation-activity" aria-label="Hoạt động Agent">
          <AgentTraceView
            traceEvents={report.trace_events}
            legacyThoughts={report.agent_thoughts}
            legacyToolCalls={report.tool_calls}
            evidences={rcaRun.evidences}
            onSelectEvidence={setSelectedEvidence}
          />
          <IncidentLogViewer evidences={rcaRun.evidences} />
        </section>

        <section className="investigation-conclusions" aria-label="Kết luận">
          <div className="summary-block">
            <div className="summary-top">
              <p className="section-heading">Tóm tắt sự cố</p>
              <div className="confidence">
                <span>Độ tin cậy</span>
                <div className="confidence-track">
                  <div className="confidence-fill" style={{ width: `${Math.round(report.overall_confidence * 100)}%` }} />
                </div>
                <strong>{Math.round(report.overall_confidence * 100)}%</strong>
              </div>
            </div>
            <p>{report.summary}</p>
          </div>

          <div className="rca-run-meta">
            <StatusBadge tone={stateTone(rcaRun.state)}>{stateLabel(rcaRun.state)}</StatusBadge>
            <span className="muted">RCA v{rcaRun.analysis_version}</span>
            <ModelExecutionInfo execution={rcaRun.llm_execution} />
          </div>

          <h4 className="section-heading">Nguyên nhân khả dĩ · xếp theo chứng cứ</h4>
          <div className="cause-list">
            {report.root_causes.map((cause) => (
              <article className="cause-item" key={cause.rank}>
                <div className="cause-head">
                  <div>
                    <span className="cause-rank">#{cause.rank}</span>
                    <span className="cause-title">{cause.title}</span>
                  </div>
                  <StatusBadge tone="info">{Math.round(cause.confidence * 100)}%</StatusBadge>
                </div>
                <p>{cause.explanation}</p>
                <div className="evidence-links">
                  <span className="section-heading">Chứng cứ</span>
                  {cause.evidence_ids.map((evidenceId) => {
                    const evidence = rcaRun.evidences?.find((item) => item.id === evidenceId);
                    return (
                      <button
                        type="button"
                        className="evidence-button"
                        key={evidenceId}
                        onClick={() => evidence && setSelectedEvidence(evidence)}
                        disabled={!evidence}
                      >
                        <FileCode2 size={11} /> {evidenceId}
                      </button>
                    );
                  })}
                </div>
              </article>
            ))}
          </div>
        </section>

        {report.suggested_actions.length > 0 && (
          <section className="investigation-actions" aria-label="Hành động đề xuất">
            <h4 className="section-heading">Hành động khuyến nghị</h4>
            <div className="action-list">
              {report.suggested_actions.map((action) => (
                <div className="action-item" key={action.priority}>
                  <div className="action-copy">
                    <span className="action-index">{String(action.priority).padStart(2, '0')}</span>
                    <div>
                      <strong>{action.action}</strong>
                      <p>{action.reason}</p>
                    </div>
                  </div>
                  <StatusBadge tone={action.risk === 'HIGH' ? 'danger' : action.risk === 'MEDIUM' ? 'warning' : 'success'}>
                    {riskLabel(action.risk)}
                  </StatusBadge>
                </div>
              ))}
            </div>
          </section>
        )}
      </div>
      {evidenceModal}
    </>
  );
};

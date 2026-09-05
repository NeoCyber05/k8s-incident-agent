import React, { useState } from 'react';
import { AlertOctagon, AlertTriangle, BrainCircuit, Check, Clipboard, FileCode2, RotateCw, X } from 'lucide-react';
import { Evidence, RcaRun } from '../../api/types';
import { AgentReasoningView } from './AgentReasoningView';
import { IncidentLogViewer } from './IncidentLogViewer';

interface Props { rcaRun?: RcaRun; onReanalyze?: () => void; isReanalyzing?: boolean; }

const stateTone = (state: RcaRun['state']) => state === 'COMPLETED' ? 'success' : state === 'FAILED' ? 'danger' : state === 'INSUFFICIENT_DATA' ? 'warning' : 'info';

export const RcaResult: React.FC<Props> = ({ rcaRun, onReanalyze, isReanalyzing }) => {
  const [selectedEvidence, setSelectedEvidence] = useState<Evidence | null>(null);
  const [copied, setCopied] = useState(false);

  if (!rcaRun) {
    return <section className="panel"><div className="state-panel"><BrainCircuit size={26} /><strong>Chưa có phân tích RCA</strong><p>Pipeline chưa khởi tạo tiến trình phân tích tự động cho sự cố này.</p></div></section>;
  }

  const report = rcaRun.report;
  const isAnalyzing = ['QUEUED', 'COLLECTING_CONTEXT', 'ANALYZING'].includes(rcaRun.state);
  const copyEvidence = async () => {
    if (!selectedEvidence) return;
    await navigator.clipboard.writeText(selectedEvidence.redacted_excerpt);
    setCopied(true);
    window.setTimeout(() => setCopied(false), 1600);
  };

  return (
    <section className="panel" aria-labelledby="rca-title">
      <header className="panel-header">
        <div className="panel-title">
          <BrainCircuit size={17} />
          <div><h3 id="rca-title">Phân tích sự cố · v{rcaRun.analysis_version}</h3><div className="panel-subtitle">{rcaRun.model || 'LLM Agent'} · bắt đầu {new Date(rcaRun.started_at).toLocaleTimeString()}</div></div>
        </div>
        <div className="masthead-actions">
          <span className="badge badge-square" data-tone={stateTone(rcaRun.state)}>{rcaRun.state}</span>
          {onReanalyze && <button className="button" onClick={onReanalyze} disabled={isReanalyzing || isAnalyzing}><RotateCw size={14} className={isReanalyzing ? 'is-spinning' : ''} />{isReanalyzing ? 'Đang khởi chạy…' : 'Phân tích lại'}</button>}
        </div>
      </header>

      <div className="panel-body section-stack">
        {rcaRun.state === 'QUEUED' && <div className="progress-state"><RotateCw size={16} className="is-spinning" /><span>Phân tích đang chờ worker tiếp nhận.</span></div>}
        {rcaRun.state === 'COLLECTING_CONTEXT' && <div className="progress-state"><RotateCw size={16} className="is-spinning" /><span>Đang truy vấn telemetry trong cửa sổ sự cố bằng PromQL và LogQL.</span></div>}
        {rcaRun.state === 'ANALYZING' && <div className="progress-state"><BrainCircuit size={16} /><span>Đã thu thập chứng cứ. LLM đang tổng hợp và phân tích nguyên nhân sự cố.</span></div>}
        {rcaRun.state === 'INSUFFICIENT_DATA' && <div className="progress-state" data-tone="warning"><AlertTriangle size={16} /><span><strong>Dữ liệu chưa đủ.</strong> Không có đủ telemetry dị biệt để đưa ra kết luận đáng tin cậy.</span></div>}
        {rcaRun.state === 'FAILED' && <div className="progress-state" data-tone="danger"><AlertOctagon size={16} /><span><strong>Phân tích thất bại.</strong> {rcaRun.error_code || 'Pipeline suy luận gặp lỗi không xác định.'}</span></div>}

        {report && <>
          <div className="summary-block">
            <div className="summary-top"><p className="section-heading">Tóm tắt sự cố</p><div className="confidence"><span>Độ tin cậy</span><div className="confidence-track"><div className="confidence-fill" style={{ width: `${Math.round(report.overall_confidence * 100)}%` }} /></div><strong>{Math.round(report.overall_confidence * 100)}%</strong></div></div>
            <p>{report.summary}</p>
          </div>

          <AgentReasoningView
            agentThoughts={report.agent_thoughts}
            toolCalls={report.tool_calls}
            model={rcaRun.model}
          />

          <IncidentLogViewer evidences={rcaRun.evidences} />

          <section>
            <h4 className="section-heading">Nguyên nhân khả dĩ · xếp theo chứng cứ</h4>
            <div className="cause-list">
              {report.root_causes.map((cause) => <article className="cause-item" key={cause.rank}>
                <div className="cause-head"><div><span className="cause-rank">#{cause.rank}</span><span className="cause-title">{cause.title}</span></div><span className="badge badge-square" data-tone="info">{Math.round(cause.confidence * 100)}%</span></div>
                <p>{cause.explanation}</p>
                <div className="evidence-links"><span className="section-heading">Chứng cứ</span>{cause.evidence_ids.map((evidenceId) => {
                  const evidence = rcaRun.evidences?.find((item) => item.id === evidenceId);
                  return <button className="evidence-button" key={evidenceId} onClick={() => evidence && setSelectedEvidence(evidence)} disabled={!evidence}><FileCode2 size={11} /> {evidenceId}</button>;
                })}</div>
              </article>)}
            </div>
          </section>

          {report.suggested_actions.length > 0 && <section>
            <h4 className="section-heading">Hành động khuyến nghị</h4>
            <div className="action-list">{report.suggested_actions.map((action) => <div className="action-item" key={action.priority}>
              <div className="action-copy"><span className="action-index">{String(action.priority).padStart(2, '0')}</span><div><strong>{action.action}</strong><p>{action.reason}</p></div></div>
              <span className="badge badge-square" data-tone={action.risk === 'HIGH' ? 'danger' : action.risk === 'MEDIUM' ? 'warning' : 'success'}>{action.risk} risk</span>
            </div>)}</div>
          </section>}

          {report.missing_data.length > 0 && <div className="progress-state" data-tone="warning"><AlertTriangle size={16} /><span>Cần bổ sung: {report.missing_data.join(' · ')}</span></div>}
        </>}
      </div>

      {selectedEvidence && <div className="modal-backdrop" onMouseDown={(event) => { if (event.target === event.currentTarget) setSelectedEvidence(null); }}>
        <section className="modal modal-sm" role="dialog" aria-modal="true" aria-labelledby="evidence-title">
          <header className="modal-header"><div className="panel-title"><FileCode2 size={17} /><div><h4 id="evidence-title">Chứng cứ {selectedEvidence.id}</h4><p>{selectedEvidence.type} · freshness {selectedEvidence.freshness}</p></div></div><button className="button button-ghost button-icon" onClick={() => setSelectedEvidence(null)} aria-label="Đóng chứng cứ"><X size={17} /></button></header>
          <div className="modal-body"><dl className="meta-list"><div className="meta-row"><dt>Query template</dt><dd className="mono">{selectedEvidence.query_template_id}</dd></div><div className="meta-row"><dt>Checksum</dt><dd className="mono">{selectedEvidence.checksum}</dd></div></dl><pre className="evidence-excerpt">{selectedEvidence.redacted_excerpt}</pre></div>
          <footer className="modal-footer"><span className="subtle">Nội dung đã qua redaction.</span><button className="button" onClick={copyEvidence}>{copied ? <Check size={14} /> : <Clipboard size={14} />}{copied ? 'Đã sao chép' : 'Sao chép excerpt'}</button></footer>
        </section>
      </div>}
    </section>
  );
};

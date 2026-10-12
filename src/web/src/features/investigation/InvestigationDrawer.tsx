import React, { useEffect, useRef, useState } from 'react';
import { ArrowLeft, ChevronDown, MessageSquarePlus, X } from 'lucide-react';
import type { AlertDetail, Hypothesis, RcaRun, SuggestedAction, TraceEvent } from '../../api/types';
import { StatusBadge } from '../../components/StatusBadge';
import { IncidentMetricsViewer } from '../alerts/IncidentMetricsViewer';
import { ModelExecutionInfo } from '../llm/ModelExecutionInfo';
import { EvidenceBlock } from './EvidenceBlock';
import { HypothesisStatusIcon } from './InvestigationNodes';
import { countHypotheses, researchStepsFor, STATUS_LABEL } from './model';
import type { InvestigationModel, InvestigationSelection } from './model';

const riskLabel: Record<SuggestedAction['risk'], string> = {
  LOW: 'Rủi ro thấp',
  MEDIUM: 'Rủi ro trung bình',
  HIGH: 'Rủi ro cao',
};
const riskTone = (risk: SuggestedAction['risk']) => (risk === 'HIGH' ? 'danger' : risk === 'MEDIUM' ? 'warning' : 'success');

const formatTime = (value?: string | null) => {
  if (!value) return null;
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString();
};

const askPrompt = (hypothesis: Hypothesis) =>
  hypothesis.status === 'VALIDATED'
    ? `Vì sao giả thuyết "${hypothesis.title}" được xác nhận? Chứng cứ nào quan trọng nhất?`
    : hypothesis.status === 'INVALIDATED'
      ? `Vì sao giả thuyết "${hypothesis.title}" bị loại bỏ?`
      : `Cần thêm dữ liệu gì để kết luận giả thuyết "${hypothesis.title}"?`;

function Confidence({ value }: { value: number }) {
  const percent = Math.round(value * 100);
  return (
    <span className="inv-confidence inv-confidence-lg">
      <span className="inv-confidence-track">
        <span style={{ width: `${percent}%` }} />
      </span>
      <b>{percent}%</b> tin cậy
    </span>
  );
}

interface ResearchStepProps {
  event: TraceEvent;
  model: InvestigationModel;
  defaultOpen?: boolean;
}

export function ResearchStep({ event, model, defaultOpen = false }: ResearchStepProps) {
  const [open, setOpen] = useState(defaultOpen);
  const title =
    event.rationale_summary ||
    (event.tool ? `Gọi công cụ ${event.tool}` : null) ||
    event.observation_summary ||
    `Bước ${event.sequence}`;
  const args = event.redacted_args && Object.keys(event.redacted_args).length > 0 ? event.redacted_args : null;
  const hasBody = Boolean(args || event.observation_summary || event.evidence_ids.length > 0);
  const started = formatTime(event.started_at ?? event.completed_at);

  return (
    <li className="inv-research-step" data-status={event.status} data-open={open}>
      <span className="inv-research-dot" aria-hidden="true" />
      <button
        type="button"
        className="inv-research-head"
        onClick={() => setOpen((value) => !value)}
        aria-expanded={open}
        disabled={!hasBody}
      >
        {hasBody ? <ChevronDown size={14} className="inv-research-chevron" aria-hidden="true" /> : <span className="inv-research-chevron" />}
        <span className="inv-research-title">{title}</span>
      </button>
      <div className="inv-research-meta">
        {event.tool ? <span className="mono">{event.tool}</span> : null}
        {started ? <span>{started}</span> : null}
      </div>
      {open && hasBody ? (
        <div className="inv-research-body">
          {args ? <pre className="inv-research-args mono">{JSON.stringify(args, null, 2)}</pre> : null}
          {event.observation_summary || event.evidence_ids.length > 0 ? (
            <div className="inv-observation">
              <h5>Quan sát</h5>
              {event.observation_summary && event.observation_summary !== title ? (
                <p>{event.observation_summary}</p>
              ) : null}
              {event.evidence_ids.map((id) => (
                <EvidenceBlock key={id} evidenceId={id} evidence={model.evidenceById.get(id)} />
              ))}
            </div>
          ) : null}
        </div>
      ) : null}
    </li>
  );
}

function ResearchSteps({ events, model }: { events: TraceEvent[]; model: InvestigationModel }) {
  if (events.length === 0) {
    return <p className="muted">Không có bước nghiên cứu nào được ghi lại cho mục này.</p>;
  }
  return (
    <ol className="inv-research-list">
      {events.map((event, index) => (
        <ResearchStep key={event.id} event={event} model={model} defaultOpen={index === 0} />
      ))}
    </ol>
  );
}

function HypothesisLink({ hypothesis, onSelect }: { hypothesis: Hypothesis; onSelect: (selection: InvestigationSelection) => void }) {
  return (
    <button
      type="button"
      className="inv-hyp-link"
      data-status={hypothesis.status}
      onClick={() => onSelect({ kind: 'hypothesis', id: hypothesis.id })}
    >
      <HypothesisStatusIcon status={hypothesis.status} size={14} />
      <span>{hypothesis.title}</span>
      <span className="inv-foot-meta">{Math.round(hypothesis.confidence * 100)}%</span>
    </button>
  );
}

interface InvestigationDrawerProps {
  selection: InvestigationSelection;
  model: InvestigationModel;
  run?: RcaRun;
  alert: AlertDetail;
  onClose: () => void;
  onSelect: (selection: InvestigationSelection) => void;
  onAsk?: (prompt: string) => void;
}

export const InvestigationDrawer: React.FC<InvestigationDrawerProps> = ({
  selection,
  model,
  run,
  alert,
  onClose,
  onSelect,
  onAsk,
}) => {
  const bodyRef = useRef<HTMLDivElement>(null);
  const report = run?.report;
  const selectionKey = JSON.stringify(selection);

  useEffect(() => {
    bodyRef.current?.scrollTo?.({ top: 0 });
  }, [selectionKey]);

  let kicker = '';
  let heading: React.ReactNode = null;
  let content: React.ReactNode = null;

  if (selection.kind === 'hypothesis') {
    const hypothesis = model.hypotheses.find((item) => item.id === selection.id);
    if (hypothesis) {
      const rootCause = report?.root_causes.find((cause) => cause.rank === hypothesis.root_cause_rank);
      const children = model.hypotheses.filter((item) => item.parent_id === hypothesis.id);
      const parent = model.hypotheses.find((item) => item.id === hypothesis.parent_id);
      kicker = 'Giả thuyết';
      heading = (
        <>
          <div className="inv-drawer-badges">
            <span className="inv-status-pill" data-status={hypothesis.status}>
              <HypothesisStatusIcon status={hypothesis.status} size={13} />
              {STATUS_LABEL[hypothesis.status]}
            </span>
            {hypothesis.root_cause_rank ? <span className="inv-rank">Nguyên nhân #{hypothesis.root_cause_rank}</span> : null}
            {hypothesis.service ? <span className="inv-chip mono">{hypothesis.service}</span> : null}
          </div>
          <h3>{hypothesis.title}</h3>
          <Confidence value={hypothesis.confidence} />
        </>
      );
      content = (
        <>
          {hypothesis.rationale ? (
            <section className="inv-drawer-section">
              <h4>Lập luận</h4>
              <p className="inv-prose">{hypothesis.rationale}</p>
            </section>
          ) : null}
          <section className="inv-drawer-section">
            <h4>Chứng cứ ủng hộ</h4>
            {hypothesis.supporting_evidence_ids.length === 0 ? (
              <p className="muted">Không có chứng cứ ủng hộ.</p>
            ) : (
              hypothesis.supporting_evidence_ids.map((id) => (
                <EvidenceBlock key={id} evidenceId={id} evidence={model.evidenceById.get(id)} />
              ))
            )}
          </section>
          {hypothesis.counter_evidence_ids.length > 0 ? (
            <section className="inv-drawer-section">
              <h4>Chứng cứ phản bác</h4>
              {hypothesis.counter_evidence_ids.map((id) => (
                <EvidenceBlock key={id} evidenceId={id} evidence={model.evidenceById.get(id)} tone="counter" />
              ))}
            </section>
          ) : null}
          {hypothesis.missing_information.length > 0 ? (
            <section className="inv-drawer-section">
              <h4>Thông tin còn thiếu</h4>
              <ul className="inv-list">
                {hypothesis.missing_information.map((item) => (
                  <li key={item}>{item}</li>
                ))}
              </ul>
            </section>
          ) : null}
          {rootCause?.causal_chain && rootCause.causal_chain.length > 0 ? (
            <section className="inv-drawer-section">
              <h4>Chuỗi lan truyền</h4>
              <ol className="inv-chain">
                {rootCause.causal_chain.map((link, index) => (
                  <li key={`${link.from_node}-${link.to_node}-${index}`}>
                    <span className="inv-chip mono">{link.from_node}</span>
                    <span aria-hidden="true">→</span>
                    <span className="inv-chip mono">{link.to_node}</span>
                    <p>{link.mechanism}</p>
                  </li>
                ))}
              </ol>
            </section>
          ) : null}
          {parent || children.length > 0 ? (
            <section className="inv-drawer-section">
              <h4>Liên quan</h4>
              <div className="inv-hyp-links">
                {parent ? <HypothesisLink hypothesis={parent} onSelect={onSelect} /> : null}
                {children.map((item) => (
                  <HypothesisLink key={item.id} hypothesis={item} onSelect={onSelect} />
                ))}
              </div>
            </section>
          ) : null}
          <section className="inv-drawer-section">
            <h4>Các bước nghiên cứu</h4>
            <ResearchSteps events={researchStepsFor(hypothesis, model.events)} model={model} />
          </section>
          {onAsk ? (
            <button type="button" className="inv-ask-button" onClick={() => onAsk(askPrompt(hypothesis))}>
              <MessageSquarePlus size={15} aria-hidden="true" /> Hỏi Agent về giả thuyết này
            </button>
          ) : null}
        </>
      );
    }
  } else if (selection.kind === 'step') {
    const step = model.steps.find((item) => item.phase === selection.phase);
    if (step) {
      kicker = 'Bước thu thập ngữ cảnh';
      heading = (
        <>
          <h3>{step.label}</h3>
          <p className="muted">
            {step.events.length} sự kiện · {step.tools.length > 0 ? step.tools.join(', ') : 'không gọi công cụ'}
          </p>
        </>
      );
      content = (
        <section className="inv-drawer-section">
          <h4>Các bước nghiên cứu</h4>
          <ResearchSteps events={step.events} model={model} />
        </section>
      );
    }
  } else if (selection.kind === 'findings') {
    const counts = countHypotheses(model.hypotheses);
    const coverage = new Map<string, number>();
    for (const item of run?.evidences ?? []) coverage.set(item.type.toUpperCase(), (coverage.get(item.type.toUpperCase()) ?? 0) + 1);
    kicker = 'Phát hiện ban đầu';
    heading = (
      <>
        <h3>Tổng hợp từ chứng cứ đã thu thập</h3>
        {report && model.phase === 'completed' ? <Confidence value={report.overall_confidence} /> : null}
      </>
    );
    content = (
      <>
        <section className="inv-drawer-section">
          <h4>Tóm tắt</h4>
          <p className="inv-prose">{report?.summary || 'Chưa có tóm tắt cho lần phân tích này.'}</p>
        </section>
        <section className="inv-drawer-section">
          <h4>Phủ chứng cứ</h4>
          {coverage.size === 0 ? (
            <p className="muted">Chưa có chứng cứ.</p>
          ) : (
            <div className="inv-coverage">
              {Array.from(coverage.entries()).map(([type, count]) => (
                <span key={type}>
                  <b className="mono">{type}</b> {count}
                </span>
              ))}
            </div>
          )}
        </section>
        {report?.missing_data && report.missing_data.length > 0 ? (
          <section className="inv-drawer-section">
            <h4>Dữ liệu còn thiếu</h4>
            <ul className="inv-list">
              {report.missing_data.map((item) => (
                <li key={item}>{item}</li>
              ))}
            </ul>
          </section>
        ) : null}
        {model.hypotheses.length > 0 ? (
          <section className="inv-drawer-section">
            <h4>
              Giả thuyết · {counts.VALIDATED} xác nhận · {counts.INCONCLUSIVE} chưa kết luận · {counts.INVALIDATED} loại bỏ
            </h4>
            <div className="inv-hyp-links">
              {model.hypotheses.map((item) => (
                <HypothesisLink key={item.id} hypothesis={item} onSelect={onSelect} />
              ))}
            </div>
          </section>
        ) : null}
      </>
    );
  } else if (selection.kind === 'alert') {
    kicker = 'Cảnh báo giám sát';
    heading = (
      <>
        <h3>{alert.alert_name}</h3>
        <p className="muted">
          Dịch vụ <span className="inv-chip mono">{alert.service}</span> · {alert.environment}
        </p>
      </>
    );
    content = (
      <>
        {alert.annotations.summary ? (
          <section className="inv-drawer-section">
            <h4>Tóm tắt cảnh báo</h4>
            <p className="inv-prose">{alert.annotations.summary}</p>
          </section>
        ) : null}
        <section className="inv-drawer-section">
          <h4>Mốc thời gian</h4>
          <dl className="inv-meta">
            <div>
              <dt>Bắt đầu</dt>
              <dd>{formatTime(alert.starts_at)}</dd>
            </div>
            <div>
              <dt>Tiếp nhận</dt>
              <dd>{formatTime(alert.received_at)}</dd>
            </div>
            {alert.ends_at ? (
              <div>
                <dt>Khắc phục</dt>
                <dd>{formatTime(alert.ends_at)}</dd>
              </div>
            ) : null}
            <div>
              <dt>Fingerprint</dt>
              <dd className="mono">{alert.fingerprint}</dd>
            </div>
          </dl>
        </section>
        <IncidentMetricsViewer service={alert.service} startsAt={alert.starts_at} endsAt={alert.ends_at} />
      </>
    );
  } else if (selection.kind === 'conclusion' && report) {
    const causes = [...report.root_causes].sort((left, right) => left.rank - right.rank);
    kicker = 'Kết luận';
    heading = (
      <>
        <h3>{causes[0]?.title ?? 'Kết luận RCA'}</h3>
        <Confidence value={report.overall_confidence} />
        {run?.llm_execution ? <ModelExecutionInfo execution={run.llm_execution} /> : null}
      </>
    );
    content = (
      <>
        <section className="inv-drawer-section">
          <h4>Tóm tắt</h4>
          <p className="inv-prose">{report.summary}</p>
        </section>
        <section className="inv-drawer-section">
          <h4>Nguyên nhân · xếp theo chứng cứ</h4>
          <div className="inv-hyp-links">
            {causes.map((cause) => {
              const hypothesis = model.hypotheses.find((item) => item.root_cause_rank === cause.rank);
              return hypothesis ? (
                <HypothesisLink key={cause.rank} hypothesis={hypothesis} onSelect={onSelect} />
              ) : (
                <div className="inv-hyp-link" key={cause.rank}>
                  <span>#{cause.rank}</span>
                  <span>{cause.title}</span>
                </div>
              );
            })}
          </div>
        </section>
        {report.suggested_actions.length > 0 ? (
          <section className="inv-drawer-section">
            <h4>Hành động khuyến nghị</h4>
            <ol className="inv-actions">
              {report.suggested_actions.map((action) => (
                <li key={action.priority}>
                  <span className="inv-action-index">{String(action.priority).padStart(2, '0')}</span>
                  <div>
                    <strong>{action.action}</strong>
                    <p>{action.reason}</p>
                  </div>
                  <StatusBadge tone={riskTone(action.risk)}>{riskLabel[action.risk]}</StatusBadge>
                </li>
              ))}
            </ol>
          </section>
        ) : null}
        {onAsk ? (
          <button
            type="button"
            className="inv-ask-button"
            onClick={() => onAsk('Đề xuất trình tự khắc phục an toàn cho kết luận này, kèm cách kiểm chứng sau mỗi bước.')}
          >
            <MessageSquarePlus size={15} aria-hidden="true" /> Hỏi Agent cách khắc phục
          </button>
        ) : null}
      </>
    );
  }

  if (!heading) {
    kicker = 'Không tìm thấy';
    heading = <h3>Mục này không còn trong lần phân tích hiện tại</h3>;
  }

  return (
    <aside className="inv-drawer" role="dialog" aria-modal="false" aria-label={`Chi tiết: ${kicker}`}>
      <header className="inv-drawer-bar">
        <button type="button" className="inv-link-button" onClick={onClose}>
          <ArrowLeft size={14} aria-hidden="true" /> Quay lại điều tra
        </button>
        <button type="button" className="inv-icon-button" onClick={onClose} aria-label="Đóng chi tiết">
          <X size={16} />
        </button>
      </header>
      <div className="inv-drawer-body" ref={bodyRef}>
        <div className="inv-drawer-heading">
          <span className="inv-kicker">{kicker}</span>
          {heading}
        </div>
        {content}
      </div>
    </aside>
  );
};

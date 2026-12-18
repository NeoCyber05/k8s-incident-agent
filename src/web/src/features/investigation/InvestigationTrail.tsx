import React from 'react';
import { ArrowUpRight, Check, Circle, CircleAlert, CircleDashed, LoaderCircle } from 'lucide-react';
import { Link } from 'react-router-dom';
import type { RcaRun } from '../../api/types';
import { AppLogo } from '../../components/AppLogo';
import { useElapsedSeconds } from '../assistant/AgentActivity';
import { compareHypotheses, nodeIdFor, STATUS_LABEL, type InvestigationModel, type InvestigationSelection, type StepTone } from './model';

interface InvestigationTrailProps {
  model: InvestigationModel;
  run?: RcaRun;
  sessionId?: string;
  /** Click: open this node on the investigation canvas. */
  onFocus: (selection: InvestigationSelection) => void;
  /** Hover: light the matching canvas node (null clears). */
  onHover: (nodeId: string | null) => void;
}

const STEP_ICON: Record<StepTone, React.ReactNode> = {
  completed: <Check size={12} strokeWidth={2.6} />,
  running: <LoaderCircle size={12} className="is-spinning" />,
  failed: <CircleAlert size={12} />,
  pending: <Circle size={10} />,
  unavailable: <CircleDashed size={12} />,
};

const PHASE_STATUS: Record<InvestigationModel['phase'], string> = {
  none: '',
  running: 'Đang điều tra',
  completed: 'Hoàn tất',
  insufficient: 'Thiếu dữ liệu',
  failed: 'Thất bại',
};

const LiveSeconds: React.FC = () => <span className="trail-timer">{useElapsedSeconds().toFixed(0)}s</span>;

const duration = (run?: RcaRun) => {
  if (!run?.started_at || !run.completed_at) return null;
  const seconds = Math.round((new Date(run.completed_at).getTime() - new Date(run.started_at).getTime()) / 1000);
  return seconds >= 60 ? `${Math.floor(seconds / 60)}m ${seconds % 60}s` : `${seconds}s`;
};

/** The RCA agent's run, told as the first turn of the incident conversation and linked to the canvas. */
export const InvestigationTrail: React.FC<InvestigationTrailProps> = ({ model, run, sessionId, onFocus, onHover }) => {
  if (model.phase === 'none') return null;
  const conclusion = run?.report?.root_causes?.[0];
  const confidence = run?.report?.overall_confidence ?? conclusion?.confidence;
  const hypotheses = [...model.hypotheses].sort(compareHypotheses);
  const link = (selection: InvestigationSelection) => ({
    onClick: () => onFocus(selection),
    onMouseEnter: () => onHover(nodeIdFor(selection)),
    onMouseLeave: () => onHover(null),
    onFocus: () => onHover(nodeIdFor(selection)),
    onBlur: () => onHover(null),
  });
  let order = 0;

  return (
    <article className="investigation-trail" data-phase={model.phase} aria-label="Hành trình điều tra của Agent">
      <header className="trail-header">
        <AppLogo size={26} />
        <div>
          <strong>Agent điều tra RCA</strong>
          <span className="trail-status" data-phase={model.phase}>
            <i aria-hidden="true" />{PHASE_STATUS[model.phase]}
            {model.phase === 'running' ? <LiveSeconds /> : duration(run) ? <span className="trail-timer">{duration(run)}</span> : null}
          </span>
        </div>
      </header>

      {model.steps.length > 0 ? (
        <ol className="trail-steps">
          {model.steps.map((step) => (
            <li key={step.phase} style={{ '--i': order++ } as React.CSSProperties}>
              <button type="button" className="trail-step" data-tone={step.tone} title="Xem trên sơ đồ" {...link({ kind: 'step', phase: step.phase })}>
                <span className="trail-step-dot" aria-hidden="true">{STEP_ICON[step.tone]}</span>
                <span className="trail-step-copy"><b>{step.label}</b>{step.headline ? <small>{step.headline}</small> : null}</span>
                {step.tools.length ? <span className="trail-step-meta">{step.tools.length} truy vấn</span> : null}
              </button>
            </li>
          ))}
        </ol>
      ) : null}

      {hypotheses.length > 0 ? (
        <div className="trail-section" style={{ '--i': order++ } as React.CSSProperties}>
          <span className="trail-section-label">{hypotheses.length} giả thuyết</span>
          <div className="trail-chips">
            {hypotheses.map((hypothesis) => (
              <button key={hypothesis.id} type="button" className="trail-chip" data-status={hypothesis.status} title={STATUS_LABEL[hypothesis.status]} aria-label={`${hypothesis.title}, ${STATUS_LABEL[hypothesis.status]}, ${Math.round(hypothesis.confidence * 100)}%`} {...link({ kind: 'hypothesis', id: hypothesis.id })}>
                <i aria-hidden="true" />{hypothesis.title}<small>{Math.round(hypothesis.confidence * 100)}%</small>
              </button>
            ))}
          </div>
        </div>
      ) : null}

      {conclusion && model.phase === 'completed' ? (
        <button type="button" className="trail-conclusion" style={{ '--i': order++ } as React.CSSProperties} {...link({ kind: 'conclusion' })}>
          <span className="trail-section-label">Kết luận</span>
          <strong>{conclusion.title}</strong>
          {confidence != null ? <span className="trail-confidence"><span style={{ width: `${Math.round(confidence * 100)}%` }} /><small>{Math.round(confidence * 100)}% tin cậy</small></span> : null}
        </button>
      ) : null}

      {sessionId ? (
        <footer className="trail-footer">
          <span>Bấm vào bước, giả thuyết hoặc kết luận để xem trên sơ đồ.</span>
          <Link to={`/assistant/${encodeURIComponent(sessionId)}`}>Mở trong Trợ lý AI<ArrowUpRight size={12} aria-hidden="true" /></Link>
        </footer>
      ) : null}
    </article>
  );
};

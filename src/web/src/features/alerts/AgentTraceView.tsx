import React, { useMemo } from 'react';
import { StatusBadge, StatusBadgeTone } from '../../components/StatusBadge';
import { Evidence, ToolCall, TraceEvent, TraceEventKind, TraceEventStatus } from '../../api/types';
import './alerts.css';

export interface AgentTraceViewProps {
  traceEvents?: TraceEvent[];
  legacyThoughts?: string[];
  legacyToolCalls?: ToolCall[];
  evidences?: Evidence[];
  onSelectEvidence?: (evidence: Evidence) => void;
}

const KIND_LABEL: Record<TraceEventKind, string> = {
  phase: 'Giai đoạn',
  rationale: 'Cơ sở',
  tool_action: 'Hành động công cụ',
  observation: 'Quan sát',
  evidence: 'Chứng cứ',
  suggested_action: 'Hành động đề xuất',
  approval: 'Phê duyệt',
  execution_result: 'Kết quả thực thi',
};

const STATUS_LABEL: Record<TraceEventStatus, string> = {
  pending: 'Đang chờ',
  running: 'Đang chạy',
  completed: 'Hoàn tất',
  failed: 'Thất bại',
  unavailable: 'Không khả dụng',
  awaiting_approval: 'Đang chờ phê duyệt',
  approved: 'Đã phê duyệt',
  rejected: 'Đã từ chối',
};

const STATUS_TONE: Record<TraceEventStatus, StatusBadgeTone> = {
  pending: 'info',
  running: 'info',
  completed: 'success',
  failed: 'danger',
  unavailable: 'warning',
  awaiting_approval: 'warning',
  approved: 'success',
  rejected: 'danger',
};

const formatTimestamp = (value?: string | null) => {
  if (!value) return null;
  const timestamp = new Date(value);
  return Number.isNaN(timestamp.getTime()) ? value : timestamp.toLocaleString();
};

const hasRedactedArgs = (args?: Record<string, unknown>) =>
  Boolean(args && Object.keys(args).length > 0);

export const AgentTraceView: React.FC<AgentTraceViewProps> = ({
  traceEvents = [],
  legacyThoughts = [],
  legacyToolCalls = [],
  evidences = [],
  onSelectEvidence,
}) => {
  const orderedEvents = useMemo(
    () => [...traceEvents].sort((left, right) => left.sequence - right.sequence),
    [traceEvents],
  );
  const evidenceById = useMemo(
    () => new Map(evidences.map((item) => [item.id, item])),
    [evidences],
  );

  if (orderedEvents.length > 0) {
    return (
      <section className="agent-trace" aria-label="Trace điều tra">
        <header className="agent-trace-header">
          <h4>Trace điều tra</h4>
          <p>Thứ tự do máy chủ ghi lại theo sequence.</p>
        </header>
        <ol className="agent-trace-spine">
          {orderedEvents.map((event) => {
            const started = formatTimestamp(event.started_at);
            const completed = formatTimestamp(event.completed_at);
            const evidenceIds = event.evidence_ids ?? [];
            return (
              <li
                className="agent-trace-event"
                data-testid="trace-event"
                data-sequence={String(event.sequence)}
                data-kind={event.kind}
                data-status={event.status}
                key={event.id}
              >
                <div className="agent-trace-rail" aria-hidden="true">
                  <span className="agent-trace-sequence">{event.sequence}</span>
                </div>
                <article className="agent-trace-card">
                  <div className="agent-trace-card-head">
                    <span className="agent-trace-kind">{KIND_LABEL[event.kind]}</span>
                    <StatusBadge tone={STATUS_TONE[event.status]}>{STATUS_LABEL[event.status]}</StatusBadge>
                  </div>
                  <dl className="agent-trace-meta">
                    <div>
                      <dt>Pha</dt>
                      <dd className="mono">{event.phase}</dd>
                    </div>
                    {started && (
                      <div>
                        <dt>Bắt đầu</dt>
                        <dd className="mono">{started}</dd>
                      </div>
                    )}
                    {completed && (
                      <div>
                        <dt>Kết thúc</dt>
                        <dd className="mono">{completed}</dd>
                      </div>
                    )}
                  </dl>
                  {event.rationale_summary && <p className="agent-trace-copy">{event.rationale_summary}</p>}
                  {event.tool && <p className="agent-trace-tool mono">{event.tool}</p>}
                  {hasRedactedArgs(event.redacted_args) && (
                    <pre className="agent-trace-args mono">{JSON.stringify(event.redacted_args, null, 2)}</pre>
                  )}
                  {event.observation_summary && <p className="agent-trace-copy">{event.observation_summary}</p>}
                  {evidenceIds.length > 0 && (
                    <div className="agent-trace-evidence-list">
                      {evidenceIds.map((evidenceId) => {
                        const evidence = evidenceById.get(evidenceId);
                        if (!evidence) {
                          return (
                            <span className="agent-trace-evidence-missing" key={evidenceId}>
                              Chứng cứ không khả dụng · {evidenceId}
                            </span>
                          );
                        }
                        return (
                          <button
                            className="agent-trace-evidence"
                            key={evidenceId}
                            onClick={() => onSelectEvidence?.(evidence)}
                            type="button"
                          >
                            {evidenceId}
                          </button>
                        );
                      })}
                    </div>
                  )}
                </article>
              </li>
            );
          })}
        </ol>
      </section>
    );
  }

  if (legacyThoughts.length === 0 && legacyToolCalls.length === 0) {
    return null;
  }

  return (
    <section className="agent-trace" aria-label="Trace điều tra">
      <header className="agent-trace-header">
        <h4>Trace điều tra</h4>
        <p>Bản ghi lịch sử không có sequence từ máy chủ.</p>
      </header>
      <p className="agent-trace-honesty" role="status">
        Không có thứ tự chính xác cho bản phân tích này
      </p>
      {legacyThoughts.length > 0 && (
        <section className="agent-trace-legacy" aria-label="Tóm tắt lập luận">
          <h5>Tóm tắt lập luận</h5>
          <ol className="agent-trace-legacy-list">
            {legacyThoughts.map((thought, index) => (
              <li key={`thought-${index}`}>{thought}</li>
            ))}
          </ol>
        </section>
      )}
      {legacyToolCalls.length > 0 && (
        <section className="agent-trace-legacy" aria-label="Hoạt động công cụ">
          <h5>Hoạt động công cụ</h5>
          <ol className="agent-trace-legacy-list">
            {legacyToolCalls.map((call, index) => (
              <li key={`tool-${call.tool}-${index}`}>
                <span className="mono">{call.tool}</span>
                {call.summary ? <p>{call.summary}</p> : null}
              </li>
            ))}
          </ol>
        </section>
      )}
    </section>
  );
};

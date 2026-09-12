import React, { useEffect, useId, useRef, useState } from 'react';
import { CircleAlert, CircleCheck, LoaderCircle, ShieldCheck } from 'lucide-react';
import { approveAction, getAction, rejectAction, toActionTimelineItem } from './actionsApi';
import type { ActionLifecycleState, ActionTimelineItem } from './types';

const TERMINAL_STATES: ReadonlySet<ActionLifecycleState> = new Set([
  'rejected',
  'expired',
  'cancelled',
  'succeeded',
  'failed',
  'inconclusive',
  'policy_denied',
]);

const DECIDABLE_STATES: ReadonlySet<ActionLifecycleState> = new Set(['awaiting_approval']);

interface ActionCardProps {
  item: ActionTimelineItem;
  onUpdated: (item: ActionTimelineItem) => void;
}

function stateLabel(state: ActionLifecycleState): string {
  switch (state) {
    case 'awaiting_approval': return 'Chờ phê duyệt';
    case 'approved': return 'Đã phê duyệt';
    case 'rejected': return 'Đã từ chối';
    case 'expired': return 'Hết hạn';
    case 'cancelled': return 'Đã hủy';
    case 'executing': return 'Đang thực thi';
    case 'verifying': return 'Đang kiểm chứng';
    case 'succeeded': return 'Thành công';
    case 'failed': return 'Thất bại';
    case 'inconclusive': return 'Không kết luận được';
    case 'policy_denied': return 'Bị chính sách từ chối';
    default: return state;
  }
}

function boundedJson(value: Record<string, unknown>): string {
  const encoded = JSON.stringify(value, null, 2);
  return encoded.length > 1200 ? `${encoded.slice(0, 1200)}\n…` : encoded;
}

export const ActionCard: React.FC<ActionCardProps> = ({ item, onUpdated }) => {
  const [intent, setIntent] = useState<'approve' | 'reject' | null>(null);
  const [reason, setReason] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const reasonRef = useRef<HTMLTextAreaElement | null>(null);
  const onUpdatedRef = useRef(onUpdated);
  const approveReasonId = useId();
  const rejectReasonId = useId();
  const terminal = TERMINAL_STATES.has(item.state);
  const canDecide = DECIDABLE_STATES.has(item.state);
  const reasonFieldId = intent === 'reject' ? rejectReasonId : approveReasonId;
  const reasonLabel = intent === 'reject' ? 'Lý do từ chối' : 'Lý do phê duyệt';
  onUpdatedRef.current = onUpdated;

  useEffect(() => {
    let cancelled = false;
    getAction(item.id)
      .then((record) => {
        if (cancelled) return;
        onUpdatedRef.current({ ...toActionTimelineItem(record, item.sequence), sequence: item.sequence });
      })
      .catch(() => {
        // Keep the streamed card when durable reload is unavailable.
      });
    return () => {
      cancelled = true;
    };
  }, [item.id, item.sequence]);

  useEffect(() => {
    if (intent) reasonRef.current?.focus();
  }, [intent]);

  const submit = async () => {
    if (!intent) return;
    setBusy(true);
    setError(null);
    try {
      const record = intent === 'approve'
        ? await approveAction(item.id, item.fingerprint, reason)
        : await rejectAction(item.id, item.fingerprint, reason);
      onUpdated({ ...toActionTimelineItem(record, item.sequence), sequence: item.sequence });
      setIntent(null);
      setReason('');
    } catch (submitError) {
      setError(submitError instanceof Error ? submitError.message : 'Không thể gửi quyết định.');
    } finally {
      setBusy(false);
    }
  };

  const Icon = item.state === 'executing' || item.state === 'verifying'
    ? LoaderCircle
    : item.state === 'failed' || item.state === 'expired' || item.state === 'rejected'
      ? CircleAlert
      : item.state === 'succeeded' || item.state === 'approved'
        ? CircleCheck
        : ShieldCheck;

  const target = item.targetSummary
    || [item.cluster, item.namespace, item.resourceKind, item.resourceName].filter(Boolean).join(' / ');

  return (
    <article className="assistant-action-card" data-testid="assistant-timeline-item" data-state={item.state}>
      <header className="assistant-action-summary">
        <span className="assistant-action-icon" data-state={item.state}>
          <Icon size={14} className={item.state === 'executing' || item.state === 'verifying' ? 'is-spinning' : undefined} />
        </span>
        <span className="assistant-action-copy">
          <span className="assistant-action-kicker">Hành động có kiểm soát</span>
          <strong>{item.name.replace(/_/g, ' ')}</strong>
          <span className="assistant-action-status">{stateLabel(item.state)}</span>
          {target ? <code className="assistant-action-target">{target}</code> : null}
        </span>
      </header>

      <dl className="assistant-action-meta">
        {item.risk ? <div><dt>Rủi ro</dt><dd>{item.risk}</dd></div> : null}
        {item.blastRadius ? <div><dt>Phạm vi ảnh hưởng</dt><dd>{item.blastRadius}</dd></div> : null}
        {item.reason ? <div><dt>Lý do đề xuất</dt><dd>{item.reason}</dd></div> : null}
        {item.verificationPlan ? <div><dt>Kiểm chứng</dt><dd>{item.verificationPlan}</dd></div> : null}
        {item.rollbackGuidance ? <div><dt>Rollback</dt><dd>{item.rollbackGuidance}</dd></div> : null}
        {item.fingerprint ? <div><dt>Fingerprint</dt><dd><code>{item.fingerprint}</code></dd></div> : null}
        {item.failureCode ? <div><dt>Mã lỗi</dt><dd>{item.failureCode}</dd></div> : null}
        {item.resultSummary ? <div><dt>Kết quả</dt><dd>{item.resultSummary}</dd></div> : null}
      </dl>

      {Object.keys(item.arguments).length > 0 ? (
        <div className="assistant-action-diff">
          <span className="assistant-action-detail-label">{item.expectedDiff ? 'Thay đổi dự kiến' : 'Tham số'}</span>
          <pre>{item.expectedDiff || boundedJson(item.arguments)}</pre>
        </div>
      ) : null}

      {canDecide && !terminal ? (
        <div className="assistant-action-controls">
          {intent == null ? (
            <>
              <button type="button" className="assistant-action-approve" onClick={() => setIntent('approve')}>
                Phê duyệt
              </button>
              <button type="button" className="assistant-action-reject" onClick={() => setIntent('reject')}>
                Từ chối
              </button>
            </>
          ) : (
            <form
              className="assistant-action-form"
              onSubmit={(event) => {
                event.preventDefault();
                void submit();
              }}
            >
              <label htmlFor={reasonFieldId}>{reasonLabel}</label>
              <textarea
                id={reasonFieldId}
                ref={reasonRef}
                required
                minLength={3}
                maxLength={512}
                value={reason}
                disabled={busy}
                onChange={(event) => setReason(event.target.value)}
              />
              <div className="assistant-action-form-actions">
                <button type="submit" disabled={busy}>
                  {intent === 'reject' ? 'Xác nhận từ chối' : 'Xác nhận phê duyệt'}
                </button>
                <button type="button" disabled={busy} onClick={() => { setIntent(null); setReason(''); }}>
                  Hủy
                </button>
              </div>
            </form>
          )}
        </div>
      ) : null}

      {error ? <p className="assistant-action-error" role="alert">{error}</p> : null}
    </article>
  );
};

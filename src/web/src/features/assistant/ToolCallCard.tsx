import React, { useState } from 'react';
import { Check, ChevronDown, CircleAlert, CircleCheck, Copy, LoaderCircle, Wrench } from 'lucide-react';
import type { ToolTimelineItem } from './types';
import { toolLabel, toolStatusLabel } from './toolPresentation';
import { useElapsedSeconds } from './AgentActivity';

interface ToolCallCardProps {
  item: ToolTimelineItem;
}

export const formatDuration = (ms: number) => (ms < 1000 ? `${Math.round(ms)} ms` : `${(ms / 1000).toFixed(1)} s`);

export const CopyButton: React.FC<{ text: string; label: string }> = ({ text, label }) => {
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    try { await navigator.clipboard.writeText(text); setCopied(true); window.setTimeout(() => setCopied(false), 1400); } catch { /* Clipboard may be blocked. */ }
  };
  return (
    <button type="button" className="assistant-copy-button" onClick={() => void copy()} aria-label={copied ? 'Đã sao chép' : label} title={label} data-copied={copied}>
      {copied ? <Check size={12} /> : <Copy size={12} />}
    </button>
  );
};

const LiveTimer: React.FC = () => {
  const elapsed = useElapsedSeconds();
  return <span className="assistant-tool-duration is-live" aria-hidden="true">{elapsed.toFixed(1)} s</span>;
};

export const ToolCallCard: React.FC<ToolCallCardProps> = ({ item }) => {
  const [open, setOpen] = useState(false);
  const isRunning = item.status === 'running';
  const Icon = isRunning ? LoaderCircle : item.status === 'error' || item.status === 'timeout' ? CircleAlert : CircleCheck;
  const queryTarget = typeof item.arguments?.template_id === 'string'
    ? item.arguments.template_id
    : typeof item.arguments?.service === 'string'
      ? item.arguments.service
      : null;
  const argumentsJson = item.arguments && Object.keys(item.arguments).length > 0 ? JSON.stringify(item.arguments, null, 2) : null;

  return (
    <article className="assistant-tool-card" data-state={item.status} data-testid="assistant-timeline-item">
      <button
        type="button"
        className="assistant-tool-summary"
        aria-expanded={open}
        onClick={() => setOpen((value) => !value)}
      >
        <span className="assistant-tool-icon" data-state={item.status}>
          {isRunning ? <Icon size={14} className="is-spinning" /> : <Icon size={14} />}
        </span>
        <span className="assistant-tool-copy">
          <span className="assistant-tool-kicker">Công cụ sử dụng</span>
          <strong>{toolLabel(item.name)}</strong>
          <span className="assistant-tool-status">{toolStatusLabel(item.status)}</span>
          {queryTarget ? <code className="assistant-tool-target">{queryTarget}</code> : null}
        </span>
        {isRunning ? <LiveTimer /> : item.durationMs != null ? <span className="assistant-tool-duration">{formatDuration(item.durationMs)}</span> : null}
        <ChevronDown size={14} className={`assistant-tool-chevron${open ? ' is-open' : ''}`} />
      </button>
      {open ? (
        <div className="assistant-tool-details">
          {argumentsJson ? (
            <div className="assistant-tool-detail-block">
              <span className="assistant-tool-detail-label"><Wrench size={11} /> Tham số truy vấn<CopyButton text={argumentsJson} label="Sao chép tham số" /></span>
              <pre>{argumentsJson}</pre>
            </div>
          ) : null}
          {item.summary ? <div className="assistant-tool-detail-block"><span className="assistant-tool-detail-label">Kết quả<CopyButton text={item.summary} label="Sao chép kết quả" /></span><p className="assistant-tool-result">{item.summary}</p></div> : null}
          {item.error ? <div className="assistant-tool-detail-block"><span className="assistant-tool-detail-label">Lỗi</span><p className="assistant-tool-error">{item.error}</p></div> : null}
        </div>
      ) : null}
    </article>
  );
};

/** Folds a run of consecutive tool calls into one summary row so the answer is not buried. */
export const ToolCallGroup: React.FC<{ items: ToolTimelineItem[] }> = ({ items }) => {
  const running = items.filter((item) => item.status === 'running').length;
  const failed = items.filter((item) => item.status === 'error' || item.status === 'timeout').length;
  const totalMs = items.reduce((sum, item) => sum + (item.durationMs ?? 0), 0);
  const [manualOpen, setManualOpen] = useState<boolean | null>(null);
  const open = manualOpen ?? running > 0;

  return (
    <section className="assistant-tool-group" data-open={open} aria-label={`${items.length} lần gọi công cụ`}>
      <button type="button" className="assistant-tool-group-summary" aria-expanded={open} onClick={() => setManualOpen(!open)}>
        <span className="assistant-tool-group-stack" aria-hidden="true">
          {items.slice(0, 4).map((item) => <i key={item.id} data-state={item.status} />)}
        </span>
        <strong>{running ? `Đang gọi công cụ · ${items.length - running}/${items.length} xong` : `Đã dùng ${items.length} công cụ`}</strong>
        {failed ? <span className="assistant-tool-group-chip" data-tone="danger">{failed} lỗi</span> : null}
        {!running && totalMs ? <span className="assistant-tool-duration">{formatDuration(totalMs)}</span> : null}
        <ChevronDown size={14} className={`assistant-tool-chevron${open ? ' is-open' : ''}`} />
      </button>
      {open ? <div className="assistant-tool-group-items">{items.map((item) => <ToolCallCard key={`tool-${item.sequence}-${item.id}`} item={item} />)}</div> : null}
    </section>
  );
};

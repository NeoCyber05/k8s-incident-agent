import React, { useState } from 'react';
import { ChevronDown, CircleAlert, CircleCheck, LoaderCircle, Wrench } from 'lucide-react';
import type { ToolTimelineItem } from './types';
import { toolLabel, toolStatusLabel } from './toolPresentation';

interface ToolCallCardProps {
  item: ToolTimelineItem;
}

export const ToolCallCard: React.FC<ToolCallCardProps> = ({ item }) => {
  const [open, setOpen] = useState(false);
  const isRunning = item.status === 'running';
  const Icon = isRunning ? LoaderCircle : item.status === 'error' || item.status === 'timeout' ? CircleAlert : CircleCheck;
  const queryTarget = typeof item.arguments?.template_id === 'string'
    ? item.arguments.template_id
    : typeof item.arguments?.service === 'string'
      ? item.arguments.service
      : null;

  return (
    <article className="assistant-tool-card" data-testid="assistant-timeline-item">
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
        {item.durationMs != null ? <span className="assistant-tool-duration">{item.durationMs} ms</span> : null}
        <ChevronDown size={14} className={`assistant-tool-chevron${open ? ' is-open' : ''}`} />
      </button>
      {open ? (
        <div className="assistant-tool-details">
          {item.arguments && Object.keys(item.arguments).length > 0 ? (
            <div className="assistant-tool-detail-block">
              <span className="assistant-tool-detail-label"><Wrench size={11} /> Tham số truy vấn</span>
              <pre>{JSON.stringify(item.arguments, null, 2)}</pre>
            </div>
          ) : null}
          {item.summary ? <div className="assistant-tool-detail-block"><span className="assistant-tool-detail-label">Kết quả</span><p className="assistant-tool-result">{item.summary}</p></div> : null}
          {item.error ? <div className="assistant-tool-detail-block"><span className="assistant-tool-detail-label">Lỗi</span><p className="assistant-tool-error">{item.error}</p></div> : null}
        </div>
      ) : null}
    </article>
  );
};

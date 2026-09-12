import React from 'react';
import { ActionCard } from './ActionCard';
import { AgentMessage } from './AgentMessage';
import { ToolCallCard } from './ToolCallCard';
import type { ActionTimelineItem, TimelineItem } from './types';

interface AssistantTimelineProps {
  items: TimelineItem[];
  onActionUpdated?: (item: ActionTimelineItem) => void;
}

export const AssistantTimeline: React.FC<AssistantTimelineProps> = ({ items, onActionUpdated }) => (
  <div className="assistant-timeline" aria-live="polite" aria-label="Luồng hội thoại Agent">
    {items.map((item, index) => {
      if (item.kind === 'user') {
        return (
          <div className="assistant-user-row" data-testid="assistant-timeline-item" key={`user-${item.sequence}-${index}`}>
            <div className="assistant-user-bubble">{item.content}</div>
          </div>
        );
      }
      if (item.kind === 'agent' || item.kind === 'answer') {
        return <AgentMessage key={`${item.kind}-${item.sequence}-${index}`} content={item.content} variant={item.kind === 'answer' ? 'answer' : 'narration'} />;
      }
      if (item.kind === 'tool') return <ToolCallCard key={`tool-${item.sequence}-${item.id}`} item={item} />;
      if (item.kind === 'action') {
        return (
          <ActionCard
            key={`action-${item.id}`}
            item={item}
            onUpdated={onActionUpdated ?? (() => undefined)}
          />
        );
      }
      return <div className="assistant-inline-error" data-testid="assistant-timeline-item" key={`error-${item.sequence}-${index}`}>{item.content}</div>;
    })}
  </div>
);

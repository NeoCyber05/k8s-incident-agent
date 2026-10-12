import React from 'react';
import { ActionCard } from './ActionCard';
import { AgentMessage } from './AgentMessage';
import { ToolCallCard } from './ToolCallCard';
import { ModelExecutionInfo } from '../llm/ModelExecutionInfo';
import type { ActionTimelineItem, TimelineItem } from './types';

interface AssistantTimelineProps {
  items: TimelineItem[];
  onActionUpdated?: (item: ActionTimelineItem) => void;
}

export const AssistantTimeline: React.FC<AssistantTimelineProps> = ({ items, onActionUpdated }) => (
  <div className="assistant-timeline" aria-live="polite" aria-label="Luồng hội thoại Agent">
    {items.map((item, index) => {
      if (item.kind === 'user') {
        let actorLabel: string | null = null;
        if (item.actor) {
          if (item.actor.source === 'TELEGRAM') {
            if (item.actor.display_name?.startsWith('@')) {
              actorLabel = item.actor.display_name;
            } else if (item.actor.display_name) {
              actorLabel = `@${item.actor.display_name}`;
            } else {
              actorLabel = `telegram:${item.actor.actor_id}`;
            }
          } else {
            actorLabel = item.actor.actor_id || 'web-operator';
          }
        }
        return (
          <div className="assistant-user-row" data-testid="assistant-timeline-item" key={`user-${item.sequence}-${index}`}>
            <div className="assistant-user-content-wrapper">
              {actorLabel ? <span className="assistant-user-actor-badge">{actorLabel}</span> : null}
              <div className="assistant-user-bubble">{item.content}</div>
            </div>
            <span className="assistant-user-avatar" aria-hidden="true">
              {(actorLabel ?? 'web-operator').replace(/^@/, '').charAt(0).toUpperCase()}
            </span>
          </div>
        );
      }
      if (item.kind === 'agent' || item.kind === 'answer') {
        return <AgentMessage key={`${item.kind}-${item.sequence}-${index}`} content={item.content} variant={item.kind === 'answer' ? 'answer' : 'narration'} />;
      }
      if (item.kind === 'tool') return <ToolCallCard key={`tool-${item.sequence}-${item.id}`} item={item} />;
      if (item.kind === 'model') return (
        <div className="assistant-model-event" data-testid="assistant-model-event" key={`model-${item.runId}`}>
          <span>Lần gọi này</span>
          <ModelExecutionInfo execution={item.execution} compact />
        </div>
      );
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

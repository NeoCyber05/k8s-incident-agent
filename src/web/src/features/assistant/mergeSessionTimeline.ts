import { reduceAssistantEvent } from './reduceAssistantEvent';
import type { SessionEventItem } from './sessionTypes';
import type { AssistantStreamEvent, TimelineItem } from './types';

export function mergeSessionTimeline(
  current: TimelineItem[],
  persisted: SessionEventItem[],
  streamed: AssistantStreamEvent[],
): TimelineItem[] {
  // Session sequences are shared by the durable log and the POST stream.
  const events = new Map(streamed.map((event) => [event.sequence, event]));
  for (const event of persisted) {
    events.set(event.sequence, {
      ...event,
      run_id: event.run_id ?? '',
      timestamp: event.created_at,
      type: event.type as AssistantStreamEvent['type'],
    });
  }
  const derived = [...events.values()]
    .sort((a, b) => a.sequence - b.sequence)
    .reduce(reduceAssistantEvent, [] as TimelineItem[]);
  // Keep an unsaved input or local connection error until the server catches up.
  const local = current.filter((item) => (item.kind === 'user' || item.kind === 'error')
    && !derived.some((saved) => saved.kind === item.kind
      && saved.sequence >= item.sequence && 'content' in saved && saved.content === item.content));
  return [...derived, ...local].sort((a, b) => a.sequence - b.sequence);
}

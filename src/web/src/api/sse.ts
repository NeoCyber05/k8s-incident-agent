import { useQueryClient } from '@tanstack/react-query';
import { useEffect, useRef } from 'react';

export type SseQueryTarget = { queryKey: readonly unknown[] };

const INVALIDATING_EVENTS = new Set(['alert.updated', 'rca.updated', 'incident.updated']);
const LIVE_EVENT_NAMES = [
  'alert.updated',
  'rca.updated',
  'rca.trace',
  'incident.updated',
  'notification.updated',
];

function extractAlertId(data?: unknown): string | undefined {
  if (!data || typeof data !== 'object') return undefined;
  const record = data as Record<string, unknown>;
  const value = record.alert_id ?? record.id;
  return typeof value === 'string' && value.length > 0 ? value : undefined;
}

export function queryKeysForSseEvent(
  eventType: string,
  data?: unknown,
): SseQueryTarget[] {
  if (!INVALIDATING_EVENTS.has(eventType)) return [];

  if (eventType === 'incident.updated') return [{ queryKey: ['incidents'] }, { queryKey: ['its', 'incidents'] }];

  const targets: SseQueryTarget[] = [
    { queryKey: ['alerts'] },
    { queryKey: ['dashboard', 'overview'] },
  ];
  const alertId = extractAlertId(data);
  if (alertId) {
    targets.splice(1, 0, { queryKey: ['alert', alertId] });
  }
  return targets;
}

export function useEventStream(topics: string[], onEvent: (eventType: string, data: any) => void) {
  const onEventRef = useRef(onEvent);
  onEventRef.current = onEvent;

  useEffect(() => {
    if (typeof EventSource === 'undefined') {
      return;
    }

    const topicsParam = topics.join(',');
    const url = `/api/v1/stream?topics=${encodeURIComponent(topicsParam)}`;
    const eventSource = new EventSource(url);

    const handleMessage = (e: MessageEvent) => {
      try {
        const data = JSON.parse(e.data);
        onEventRef.current(e.type || 'message', data);
      } catch (err) {
        // Heartbeat or malformed
      }
    };

    for (const name of LIVE_EVENT_NAMES) eventSource.addEventListener(name, handleMessage);
    eventSource.addEventListener('message', handleMessage);

    return () => {
      eventSource.close();
    };
  }, [topics.join(',')]);
}

type TraceStep = { sequence: number };

export function mergeTraceStep<T extends TraceStep>(existing: T[] | undefined, step: T): T[] {
  const others = (existing ?? []).filter((item) => item.sequence !== step.sequence);
  return [...others, step].sort((a, b) => a.sequence - b.sequence);
}

export function useRealtimeQueryInvalidation() {
  const queryClient = useQueryClient();

  useEventStream(['alert', 'rca', 'incident'], (eventType, data) => {
    if (eventType === 'rca.trace' && typeof data?.run_id === 'string') {
      const key = ['rca-trace', data.run_id];
      if (data.truncated || !data.event) {
        void queryClient.invalidateQueries({ queryKey: key });
      } else {
        queryClient.setQueryData(key, (old: TraceStep[] | undefined) => mergeTraceStep(old, data.event));
      }
      return;
    }
    for (const target of queryKeysForSseEvent(eventType, data)) {
      void queryClient.invalidateQueries(target);
    }
  });
}

export function RealtimeQueryInvalidation() {
  useRealtimeQueryInvalidation();
  return null;
}

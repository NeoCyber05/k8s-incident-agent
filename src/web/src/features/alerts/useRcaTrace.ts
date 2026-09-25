import { useQuery } from '@tanstack/react-query';
import type { TraceEvent } from '../../api/types';
import { fetchRcaTrace } from './rcaTraceApi';

/** Live RCA steps; SSE `rca.trace` events are merged into this cache by the realtime bridge. */
export function useRcaTrace(runId: string | undefined, enabled: boolean) {
  return useQuery<TraceEvent[]>({
    queryKey: ['rca-trace', runId],
    queryFn: () => fetchRcaTrace(runId!),
    enabled: Boolean(runId) && enabled,
    staleTime: Infinity,
  });
}

import type { TraceEvent } from '../../api/types';

export async function fetchRcaTrace(runId: string): Promise<TraceEvent[]> {
  const res = await fetch(`/api/v1/rca-runs/${encodeURIComponent(runId)}/trace`);
  if (!res.ok) throw new Error(`Failed to fetch RCA trace: ${res.statusText}`);
  return (await res.json()).items;
}

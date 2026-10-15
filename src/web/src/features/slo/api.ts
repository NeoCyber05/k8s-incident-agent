import type { SloOverview } from './types';

export async function fetchSloOverview({ signal }: { signal?: AbortSignal } = {}): Promise<SloOverview> {
  const response = await fetch('/api/v1/slo', { signal });
  if (!response.ok) throw new Error(`Không tải được SLO (HTTP ${response.status})`);
  return response.json();
}

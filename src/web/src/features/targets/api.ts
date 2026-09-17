import type { OperationalTargetSummary, OperationalTargetContext } from '../../api/types';

const API_BASE = '/api/v1/targets';

export async function fetchTargets(): Promise<OperationalTargetSummary[]> {
  const res = await fetch(API_BASE);
  if (!res.ok) {
    throw new Error(`Failed to fetch targets: ${res.statusText}`);
  }
  return res.json();
}

export async function fetchTarget(targetId: string): Promise<OperationalTargetContext> {
  const res = await fetch(`${API_BASE}/${encodeURIComponent(targetId)}`);
  if (!res.ok) {
    throw new Error(`Failed to fetch target ${targetId}: ${res.statusText}`);
  }
  return res.json();
}

export const targetsApi = {
  list: fetchTargets,
  get: fetchTarget,
};


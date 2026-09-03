import {
  LabRunReceipt,
  LabScenariosResponse,
  LabSuitesResponse,
  StartLabRunRequest,
} from '../../api/types';

const API_BASE = '/api/v1/lab';

export async function fetchLabSuites(): Promise<LabSuitesResponse> {
  const res = await fetch(`${API_BASE}/suites`);
  if (!res.ok) {
    throw new Error(`Failed to fetch lab suites: ${res.statusText}`);
  }
  return res.json();
}

export async function fetchLabScenarios(suiteId?: string): Promise<LabScenariosResponse> {
  const query = new URLSearchParams();
  if (suiteId) query.set('suite_id', suiteId);
  const url = query.toString() ? `${API_BASE}/scenarios?${query.toString()}` : `${API_BASE}/scenarios`;
  const res = await fetch(url);
  if (!res.ok) {
    throw new Error(`Failed to fetch lab scenarios: ${res.statusText}`);
  }
  return res.json();
}

export async function startLabRun(request: StartLabRunRequest): Promise<LabRunReceipt> {
  const res = await fetch(`${API_BASE}/runs`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(request),
  });
  if (!res.ok) {
    const errorData = await res.json().catch(() => null);
    const detail = errorData?.detail || errorData?.message || res.statusText;
    throw new Error(`Failed to start lab run: ${detail}`);
  }
  return res.json();
}

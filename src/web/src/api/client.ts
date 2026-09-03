import { AlertDetail, AlertListResponse, RcaRun } from './types';

const API_BASE = '/api/v1';

export async function fetchAlerts(params?: {
  service?: string;
  environment?: string;
  status?: string;
  severity?: string;
  limit?: number;
  cursor?: string;
}): Promise<AlertListResponse> {
  const query = new URLSearchParams();
  if (params?.service) query.set('service', params.service);
  if (params?.environment) query.set('environment', params.environment);
  if (params?.status) query.set('status', params.status);
  if (params?.severity) query.set('severity', params.severity);
  if (params?.limit) query.set('limit', String(params.limit));
  if (params?.cursor) query.set('cursor', params.cursor);

  const res = await fetch(`${API_BASE}/alerts?${query.toString()}`);
  if (!res.ok) {
    throw new Error(`Failed to fetch alerts: ${res.statusText}`);
  }
  return res.json();
}

export async function fetchAlertDetail(alertId: string): Promise<AlertDetail> {
  const res = await fetch(`${API_BASE}/alerts/${alertId}`);
  if (!res.ok) {
    throw new Error(`Failed to fetch alert ${alertId}: ${res.statusText}`);
  }
  return res.json();
}

export async function fetchRcaRun(runId: string): Promise<RcaRun> {
  const res = await fetch(`${API_BASE}/rca-runs/${runId}`);
  if (!res.ok) {
    throw new Error(`Failed to fetch RCA run ${runId}: ${res.statusText}`);
  }
  return res.json();
}

export async function reanalyzeAlert(alertId: string): Promise<{ status: string; run_id: string }> {
  const res = await fetch(`${API_BASE}/alerts/${alertId}/reanalyze`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
  });
  if (!res.ok) {
    throw new Error(`Failed to trigger reanalysis: ${res.statusText}`);
  }
  return res.json();
}

export async function triggerSimulation(mode: 'high_error' | 'high_latency' | 'instant'): Promise<{
  status: string;
  mode: string;
  message: string;
  alert_ids?: string[];
}> {
  const res = await fetch(`${API_BASE}/demo/simulate?mode=${mode}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
  });
  if (!res.ok) {
    throw new Error(`Failed to trigger simulation: ${res.statusText}`);
  }
  return res.json();
}

export async function fetchBenchmarkScenarios(): Promise<{ items: import('./types').BenchmarkScenario[]; total: number }> {
  const res = await fetch(`${API_BASE}/demo/benchmark-scenarios`);
  if (!res.ok) {
    throw new Error(`Failed to fetch benchmark scenarios: ${res.statusText}`);
  }
  return res.json();
}

export async function triggerBenchmarkSimulation(scenarioId: string, environment = 'production'): Promise<{
  status: string;
  mode: string;
  scenario: import('./types').BenchmarkScenario;
  message: string;
  accepted: number;
}> {
  const res = await fetch(`${API_BASE}/demo/simulate-benchmark?scenario_id=${encodeURIComponent(scenarioId)}&environment=${encodeURIComponent(environment)}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
  });
  if (!res.ok) {
    const errorText = await res.text();
    throw new Error(`Failed to trigger benchmark simulation: ${errorText || res.statusText}`);
  }
  return res.json();
}


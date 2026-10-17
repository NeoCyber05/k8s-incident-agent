import {
  LabRunReceipt,
  LabRun,
  LabRunsResponse,
  LabApplicationsResponse,
  LabScenariosResponse,
  LabSuitesResponse,
  StartLabRunRequest,
  LabReadiness,
  LabScenarioReadiness,
  LabDomain,
} from '../../api/types';

const API_BASE = '/api/v1/lab';

export interface ScenarioReadinessQuery {
  domain?: LabDomain;
  suiteId: string;
  scenarioId: string;
}

/** Legacy shape: AIOpsLab runtime/Kubernetes readiness only, no query params. */
export async function fetchLabReadiness(): Promise<LabReadiness> {
  const res = await fetch(`${API_BASE}/readiness`);
  if (!res.ok) throw new Error(`Failed to check lab readiness: ${res.statusText}`);
  return res.json();
}

/**
 * Scenario-scoped readiness: routes through the scenario's own runtime
 * driver (Cloud/AIOpsLab or IoT/ITS simulator) and returns its own checks --
 * e.g. an IoT scenario never depends on AIOpsLab/Kubernetes being up.
 */
export async function fetchScenarioReadiness(query: ScenarioReadinessQuery): Promise<LabScenarioReadiness> {
  const params = new URLSearchParams({ suite_id: query.suiteId, scenario_id: query.scenarioId });
  if (query.domain) params.set('domain', query.domain);
  const res = await fetch(`${API_BASE}/readiness?${params.toString()}`);
  if (!res.ok) throw new Error(`Failed to check scenario readiness: ${res.statusText}`);
  return res.json();
}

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

export async function fetchLabApplications(): Promise<LabApplicationsResponse> {
  const res = await fetch(`${API_BASE}/applications`);
  if (!res.ok) throw new Error(`Failed to fetch lab applications: ${res.statusText}`);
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

export async function fetchLabRun(runId: string): Promise<LabRun> {
  const res = await fetch(`${API_BASE}/runs/${encodeURIComponent(runId)}`);
  if (!res.ok) throw new Error(`Failed to fetch lab run: ${res.statusText}`);
  return res.json();
}

export function fetchActiveLabRuns(): Promise<LabRunsResponse>;
export function fetchActiveLabRuns(domain: LabDomain): Promise<LabRunsResponse>;
export async function fetchActiveLabRuns(domain?: LabDomain): Promise<LabRunsResponse> {
  const params = new URLSearchParams({ active: 'true' });
  if (domain) params.set('domain', domain);
  const res = await fetch(`${API_BASE}/runs?${params.toString()}`);
  if (!res.ok) throw new Error(`Failed to fetch active lab runs: ${res.statusText}`);
  return res.json();
}

export async function recoverLabRun(runId: string): Promise<LabRun> {
  const res = await fetch(`${API_BASE}/runs/${encodeURIComponent(runId)}/recover`, { method: 'POST' });
  if (!res.ok) {
    const errorData = await res.json().catch(() => null);
    throw new Error(`Failed to recover lab run: ${errorData?.detail || res.statusText}`);
  }
  return res.json();
}

export async function cancelLabRun(runId: string): Promise<LabRun> {
  const res = await fetch(`${API_BASE}/runs/${encodeURIComponent(runId)}/cancel`, { method: 'POST' });
  if (!res.ok) {
    const errorData = await res.json().catch(() => null);
    throw new Error(`Không dừng được mô phỏng: ${errorData?.detail || res.statusText}`);
  }
  return res.json();
}

const DEMO_BASE = '/api/v1/demo';

export interface ServiceStatusResponse {
  service: string;
  sample_service: {
    connected: boolean;
    url: string | null;
    health?: { status: string; service: string; environment: string };
    mode: string;
  };
  prometheus: {
    connected: boolean;
    url: string | null;
  };
}

export async function fetchServiceStatus(): Promise<ServiceStatusResponse> {
  const res = await fetch(`${DEMO_BASE}/service/status`);
  if (!res.ok) {
    throw new Error(`Failed to fetch service status: ${res.statusText}`);
  }
  return res.json();
}

export async function setServiceFailureMode(mode: 'normal' | 'high_error' | 'high_latency'): Promise<any> {
  const res = await fetch(`${DEMO_BASE}/service/failure-mode`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ mode, enabled: true }),
  });
  if (!res.ok) {
    const errorData = await res.json().catch(() => null);
    throw new Error(errorData?.detail || `Failed to set failure mode: ${res.statusText}`);
  }
  return res.json();
}

export async function generateServiceWorkload(requests: number = 10, concurrency: number = 2): Promise<any> {
  const res = await fetch(`${DEMO_BASE}/service/workload`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ requests, concurrency }),
  });
  if (!res.ok) {
    const errorData = await res.json().catch(() => null);
    throw new Error(errorData?.detail || `Failed to generate workload: ${res.statusText}`);
  }
  return res.json();
}

export async function fetchPrometheusMetrics(query?: string): Promise<any> {
  const params = query ? `?query=${encodeURIComponent(query)}` : '';
  const res = await fetch(`${DEMO_BASE}/prometheus/query${params}`);
  if (!res.ok) {
    const errorData = await res.json().catch(() => null);
    throw new Error(errorData?.detail || `Failed to query Prometheus: ${res.statusText}`);
  }
  return res.json();
}

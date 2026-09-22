import {
  DashboardOverviewResponse,
  TelemetryQueryRangeResponse,
  TelemetryLogsResponse,
} from '../../api/types';

const API_BASE = '/api/v1';

export async function fetchDashboardOverview(params?: {
  sourceId?: string;
  applicationId?: string;
}): Promise<DashboardOverviewResponse> {
  const query = new URLSearchParams();
  if (params?.sourceId) query.set('source_id', params.sourceId);
  if (params?.applicationId) query.set('application_id', params.applicationId);
  const suffix = query.toString() ? `?${query.toString()}` : '';
  const res = await fetch(`${API_BASE}/dashboard/overview${suffix}`);
  if (!res.ok) {
    throw new Error(`Failed to fetch dashboard overview: ${res.statusText}`);
  }
  return res.json();
}

export async function fetchCanonicalSignalRange(params: {
  signal: 'traffic' | 'errors' | 'latency_p95' | 'saturation';
  applicationId: string;
  sourceId: string;
  start: number;
  end: number;
  step?: string;
}): Promise<TelemetryQueryRangeResponse> {
  const q = new URLSearchParams({
    application_id: params.applicationId,
    source_id: params.sourceId,
    start: String(params.start),
    end: String(params.end),
    step: params.step || '15s',
  });
  const res = await fetch(`${API_BASE}/telemetry/signals/${params.signal}/query_range?${q}`);
  if (!res.ok) throw new Error(`Failed to query canonical signal: ${res.statusText}`);
  return res.json();
}

export async function fetchTelemetryQueryRange(params: {
  query: string;
  start: number;
  end: number;
  step?: string;
}): Promise<TelemetryQueryRangeResponse> {
  const q = new URLSearchParams({
    query: params.query,
    start: String(params.start),
    end: String(params.end),
    step: params.step || '15s',
  });

  const res = await fetch(`${API_BASE}/telemetry/query_range?${q.toString()}`);
  if (!res.ok) {
    throw new Error(`Failed to query telemetry range: ${res.statusText}`);
  }
  return res.json();
}

export async function fetchTelemetryLogs(params?: {
  query?: string;
  limit?: number;
  start?: number;
  end?: number;
}): Promise<TelemetryLogsResponse> {
  const q = new URLSearchParams();
  if (params?.query) q.set('query', params.query);
  if (params?.limit) q.set('limit', String(params.limit));
  if (params?.start) q.set('start', String(params.start));
  if (params?.end) q.set('end', String(params.end));

  const res = await fetch(`${API_BASE}/telemetry/logs?${q.toString()}`);
  if (!res.ok) {
    throw new Error(`Failed to query telemetry logs: ${res.statusText}`);
  }
  return res.json();
}

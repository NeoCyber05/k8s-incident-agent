import type {
  EventsOverlayMetric,
  K8sClusterOverviewResponse,
  K8sEventsOverlayResponse,
  K8sPodLogsResponse,
  K8sTracesResponse,
  K8sTraceWaterfall,
  K8sWorkloadsResponse,
} from './types';

const API_BASE = '/api/v1/k8s';

export const k8sKeys = {
  all: ['k8s'] as const,
  overview: (namespace?: string, windowMinutes?: number) =>
    [...k8sKeys.all, 'overview', namespace ?? '', windowMinutes ?? 15] as const,
  workloads: (filters: { namespace?: string; kind?: string; status?: string; search?: string }) =>
    [...k8sKeys.all, 'workloads', filters] as const,
  events: (filters: {
    namespace?: string;
    metric?: EventsOverlayMetric;
    eventType?: string;
    windowMinutes?: number;
    involvedName?: string;
  }) => [...k8sKeys.all, 'events', filters] as const,
  podLogs: (namespace: string, podName: string, container?: string, previous?: boolean) =>
    [...k8sKeys.all, 'pod-logs', namespace, podName, container ?? '', Boolean(previous)] as const,
  traces: (filters: { service?: string; namespace?: string; durationMinutes?: number; onlyErrors?: boolean }) =>
    [...k8sKeys.all, 'traces', filters] as const,
  traceDetail: (traceId: string) => [...k8sKeys.all, 'trace', traceId] as const,
};

export async function fetchK8sClusterOverview(params?: {
  namespace?: string;
  sourceId?: string;
  windowMinutes?: number;
  signal?: AbortSignal;
}): Promise<K8sClusterOverviewResponse> {
  const q = new URLSearchParams();
  if (params?.namespace) q.set('namespace', params.namespace);
  if (params?.sourceId) q.set('source_id', params.sourceId);
  if (params?.windowMinutes) q.set('window_minutes', String(params.windowMinutes));
  const suffix = q.toString() ? `?${q.toString()}` : '';
  const res = await fetch(`${API_BASE}/cluster/overview${suffix}`, { signal: params?.signal });
  if (!res.ok) throw new Error(`Không tải được tổng quan cụm K8s (${res.status})`);
  return res.json();
}

export async function fetchK8sWorkloads(params?: {
  namespace?: string;
  kind?: string;
  status?: string;
  search?: string;
  limit?: number;
  signal?: AbortSignal;
}): Promise<K8sWorkloadsResponse> {
  const q = new URLSearchParams();
  if (params?.namespace) q.set('namespace', params.namespace);
  if (params?.kind && params.kind !== 'all') q.set('kind', params.kind);
  if (params?.status && params.status !== 'all') q.set('status', params.status);
  if (params?.search) q.set('search', params.search);
  if (params?.limit) q.set('limit', String(params.limit));
  const suffix = q.toString() ? `?${q.toString()}` : '';
  const res = await fetch(`${API_BASE}/workloads${suffix}`, { signal: params?.signal });
  if (!res.ok) throw new Error(`Không tải được danh sách workloads K8s (${res.status})`);
  return res.json();
}

export async function fetchK8sEventsOverlay(params?: {
  namespace?: string;
  involvedKind?: string;
  involvedName?: string;
  eventType?: string;
  windowMinutes?: number;
  metric?: EventsOverlayMetric;
  limit?: number;
  signal?: AbortSignal;
}): Promise<K8sEventsOverlayResponse> {
  const q = new URLSearchParams();
  if (params?.namespace) q.set('namespace', params.namespace);
  if (params?.involvedKind) q.set('involved_kind', params.involvedKind);
  if (params?.involvedName) q.set('involved_name', params.involvedName);
  if (params?.eventType && params.eventType !== 'all') q.set('event_type', params.eventType);
  if (params?.windowMinutes) q.set('window_minutes', String(params.windowMinutes));
  if (params?.metric) q.set('metric', params.metric);
  if (params?.limit) q.set('limit', String(params.limit));
  const suffix = q.toString() ? `?${q.toString()}` : '';
  const res = await fetch(`${API_BASE}/events${suffix}`, { signal: params?.signal });
  if (!res.ok) throw new Error(`Không tải được dòng thời gian sự kiện K8s (${res.status})`);
  return res.json();
}

export async function fetchK8sPodLogs(params: {
  namespace: string;
  podName: string;
  container?: string;
  tailLines?: number;
  previous?: boolean;
  signal?: AbortSignal;
}): Promise<K8sPodLogsResponse> {
  const q = new URLSearchParams();
  if (params.container) q.set('container', params.container);
  if (params.tailLines) q.set('tail_lines', String(params.tailLines));
  if (params.previous) q.set('previous', 'true');
  const suffix = q.toString() ? `?${q.toString()}` : '';
  const res = await fetch(
    `${API_BASE}/pods/${encodeURIComponent(params.namespace)}/${encodeURIComponent(params.podName)}/logs${suffix}`,
    { signal: params.signal },
  );
  if (!res.ok) throw new Error(`Không tải được log pod (${res.status})`);
  return res.json();
}

export async function fetchK8sTraces(params?: {
  service?: string;
  applicationId?: string;
  namespace?: string;
  durationMinutes?: number;
  limit?: number;
  onlyErrors?: boolean;
  signal?: AbortSignal;
}): Promise<K8sTracesResponse> {
  const q = new URLSearchParams();
  if (params?.service) q.set('service', params.service);
  if (params?.applicationId) q.set('application_id', params.applicationId);
  if (params?.namespace) q.set('namespace', params.namespace);
  if (params?.durationMinutes) q.set('duration_minutes', String(params.durationMinutes));
  if (params?.limit) q.set('limit', String(params.limit));
  if (params?.onlyErrors) q.set('only_errors', 'true');
  const suffix = q.toString() ? `?${q.toString()}` : '';
  const res = await fetch(`${API_BASE}/traces${suffix}`, { signal: params?.signal });
  if (!res.ok) throw new Error(`Không tải được danh sách trace (${res.status})`);
  return res.json();
}

export async function fetchK8sTraceDetail(traceId: string, signal?: AbortSignal): Promise<K8sTraceWaterfall> {
  const res = await fetch(`${API_BASE}/traces/${encodeURIComponent(traceId)}`, { signal });
  if (!res.ok) throw new Error(`Không tìm thấy trace ${traceId} (${res.status})`);
  return res.json();
}

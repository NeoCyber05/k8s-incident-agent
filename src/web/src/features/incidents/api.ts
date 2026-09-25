import type {
  IncidentDetailResponse,
  IncidentFilters,
  IncidentListResponse,
  IncidentSeverity,
  IncidentStatus,
  IncidentSummaryResponse,
  SubjectKind,
} from './types';

const API_BASE = '/api/v1';

const ALLOWED_STATUSES = new Set<IncidentStatus>(['OPEN', 'RECOVERY_PENDING', 'CLOSED']);
const ALLOWED_SEVERITIES = new Set<IncidentSeverity>(['critical', 'warning', 'info', 'unknown']);
const ALLOWED_SUBJECT_KINDS = new Set<SubjectKind>(['application', 'unknown']);

export function readIncidentFilters(searchParams: URLSearchParams): IncidentFilters {
  const filters: IncidentFilters = {};
  const status = searchParams.get('status') as IncidentStatus | null;
  const severity = searchParams.get('severity') as IncidentSeverity | null;
  const search = searchParams.get('search');
  const subjectKind = searchParams.get('subject_kind') as SubjectKind | null;
  const subjectId = searchParams.get('subject_id');
  const cursor = searchParams.get('cursor');

  if (status && ALLOWED_STATUSES.has(status)) filters.status = status;
  if (severity && ALLOWED_SEVERITIES.has(severity)) filters.current_severity = severity;
  if (subjectKind && ALLOWED_SUBJECT_KINDS.has(subjectKind)) filters.subject_kind = subjectKind;
  if (subjectId) filters.subject_id = subjectId;
  if (search && search.trim()) filters.search = search.trim();
  if (cursor) filters.cursor = cursor;

  return filters;
}

export const incidentKeys = {
  all: ['incidents'] as const,
  summary: () => [...incidentKeys.all, 'summary'] as const,
  lists: () => [...incidentKeys.all, 'list'] as const,
  list: (filters: IncidentFilters) => [...incidentKeys.lists(), filters] as const,
  details: () => [...incidentKeys.all, 'detail'] as const,
  detail: (id: string) => [...incidentKeys.details(), id] as const,
};

export async function fetchIncidents(params?: IncidentFilters): Promise<IncidentListResponse> {
  const query = new URLSearchParams();
  if (params?.status) query.set('status', params.status);
  if (params?.current_severity) query.set('current_severity', params.current_severity);
  if (params?.subject_kind) query.set('subject_kind', params.subject_kind);
  if (params?.subject_id) query.set('subject_id', params.subject_id);
  if (params?.search) query.set('search', params.search);
  if (params?.limit) query.set('limit', String(params.limit));
  if (params?.cursor) query.set('cursor', params.cursor);

  const res = await fetch(`${API_BASE}/incidents?${query.toString()}`);
  if (!res.ok) {
    throw new Error(`Failed to fetch incidents: ${res.statusText}`);
  }
  return res.json();
}

export async function fetchIncidentSummary(): Promise<IncidentSummaryResponse> {
  const res = await fetch(`${API_BASE}/incidents/summary`);
  if (!res.ok) {
    throw new Error(`Failed to fetch incident summary: ${res.statusText}`);
  }
  return res.json();
}

export async function fetchIncident(incidentId: string): Promise<IncidentDetailResponse> {
  const res = await fetch(`${API_BASE}/incidents/${incidentId}`);
  if (!res.ok) {
    throw new Error(`Failed to fetch incident ${incidentId}: ${res.statusText}`);
  }
  return res.json();
}

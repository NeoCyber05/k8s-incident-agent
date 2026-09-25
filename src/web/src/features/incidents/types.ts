export type IncidentStatus = 'OPEN' | 'RECOVERY_PENDING' | 'CLOSED';
export type IncidentSeverity = 'critical' | 'warning' | 'info' | 'unknown';
export type SubjectKind = 'application' | 'unknown';

export interface ObservedSubjectRef {
  kind: SubjectKind;
  id: string | null;
  display_name: string;
}

export interface IncidentListItem {
  id: string;
  title: string;
  status: IncidentStatus;
  current_severity: IncidentSeverity;
  primary_subject: ObservedSubjectRef;
  alert_count: number;
  opened_at: string;
  last_operational_activity_at: string;
  activity_time_estimated: boolean;
  session_id: string | null;
  correlation_rule_label: string;
}

export interface IncidentListResponse {
  items: IncidentListItem[];
  next_cursor: string | null;
  total: number;
}

export interface IncidentSummaryResponse {
  open_count: number;
  critical_count: number;
  recovery_pending_count: number;
  closed_count: number;
}

export interface IncidentFilters {
  status?: IncidentStatus;
  current_severity?: IncidentSeverity;
  subject_kind?: SubjectKind;
  subject_id?: string;
  search?: string;
  limit?: number;
  cursor?: string;
}

export interface LinkedAlertSummary {
  id: string;
  fingerprint: string;
  alert_name: string;
  service: string;
  environment: string;
  severity: string;
  status: string;
  starts_at: string;
  resolved_at: string | null;
  latest_rca_state: string | null;
  latest_rca_id: string | null;
}

export interface IncidentDetailResponse {
  id: string;
  title: string;
  status: IncidentStatus;
  current_severity: IncidentSeverity;
  primary_subject: ObservedSubjectRef;
  correlation_rule_label: string;
  correlation_key: string;
  opened_at: string;
  last_operational_activity_at: string;
  activity_time_estimated: boolean;
  session_id: string | null;
  recovery_close_after: string | null;
  alerts: LinkedAlertSummary[];
}

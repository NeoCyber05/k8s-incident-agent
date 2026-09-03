export type AlertStatus = 'FIRING' | 'RESOLVED';
export type Severity = 'critical' | 'warning' | 'info';

export interface Alert {
  id: string;
  fingerprint: string;
  alert_name: string;
  service: string;
  environment: string;
  severity: Severity;
  status: AlertStatus;
  starts_at: string;
  ends_at: string | null;
  labels: Record<string, string>;
  annotations: Record<string, string>;
  received_at: string;
  version: number;
}

export interface RootCause {
  rank: number;
  title: string;
  explanation: string;
  confidence: number;
  evidence_ids: string[];
}

export interface SuggestedAction {
  priority: number;
  action: string;
  reason: string;
  risk: 'LOW' | 'MEDIUM' | 'HIGH';
}

export interface Evidence {
  id: string;
  type: string;
  query_template_id: string;
  checksum: string;
  redacted_excerpt: string;
  freshness: string;
}

export interface RcaReport {
  id: string;
  summary: string;
  root_causes: RootCause[];
  suggested_actions: SuggestedAction[];
  missing_data: string[];
  overall_confidence: number;
  created_at: string;
}

export interface RcaRun {
  id: string;
  analysis_version: number;
  state: 'QUEUED' | 'COLLECTING_CONTEXT' | 'ANALYZING' | 'COMPLETED' | 'FAILED' | 'INSUFFICIENT_DATA';
  provider?: string;
  model?: string;
  started_at: string;
  completed_at?: string;
  error_code?: string;
  report?: RcaReport;
  evidences?: Evidence[];
}

export interface NotificationStatusInfo {
  id: string;
  channel: 'TELEGRAM';
  state: 'PENDING' | 'SENDING' | 'SENT' | 'RETRYING' | 'FAILED';
  attempt: number;
  provider_message_id?: string;
  last_error?: string;
  created_at: string;
  updated_at: string;
}

export interface AlertDetail extends Alert {
  latest_rca?: RcaRun;
  notification?: NotificationStatusInfo;
}

export interface AlertListResponse {
  items: Alert[];
  next_cursor?: string;
  total: number;
}

export interface LabSuite {
  suite_id: string;
  name: string;
  description: string;
  scenario_count: number;
}

export interface LabScenarioMetadata {
  name: string;
  application: string;
  problem_id: string;
  service: string;
  environment: string;
  severity: Severity;
  description: string;
  fault_type: string;
  phase: string;
}

export interface LabScenario {
  suite_id: string;
  scenario_id: string;
  public_metadata: LabScenarioMetadata;
  execution_mode: 'fixture' | 'telemetry';
  signal_family: string;
  log_type?: string | null;
}

export interface LabSuitesResponse {
  items: LabSuite[];
  total: number;
}

export interface LabScenariosResponse {
  items: LabScenario[];
  total: number;
}

export interface LabRunReceipt {
  run_id: string;
  accepted: number;
  execution_mode: string;
  message: string;
}

export interface StartLabRunRequest {
  suite_id: string;
  scenario_id: string;
  environment?: string;
}


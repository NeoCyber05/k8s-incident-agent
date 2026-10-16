export type AlertStatus = 'FIRING' | 'RESOLVED';
export type Severity = 'critical' | 'warning' | 'info';
import type { LlmExecutionSnapshot } from '../features/llm/types';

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

export interface CausalLink {
  from_node: string;
  to_node: string;
  mechanism: string;
  evidence_ids: string[];
}

export interface RootCause {
  rank: number;
  title: string;
  explanation: string;
  confidence: number;
  evidence_ids: string[];
  service?: string | null;
  causal_chain?: CausalLink[];
}

export type HypothesisStatus = 'VALIDATED' | 'INCONCLUSIVE' | 'INVALIDATED';

export interface Hypothesis {
  id: string;
  parent_id?: string | null;
  title: string;
  service?: string | null;
  status: HypothesisStatus;
  confidence: number;
  rationale: string;
  supporting_evidence_ids: string[];
  counter_evidence_ids: string[];
  missing_information: string[];
  root_cause_rank?: number | null;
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
  parameters?: Record<string, unknown>;
  time_range?: Record<string, unknown>;
  checksum: string;
  redacted_excerpt: string;
  parsed?: LogEntry[];
  metadata?: Record<string, unknown>;
  freshness: string;
}

export interface LogEntry {
  timestamp?: string | null;
  severity?: string;
  message?: string;
  event_type?: string;
  service?: string;
  environment?: string;
  attributes?: Record<string, unknown>;
  [key: string]: unknown;
}

export interface ToolCall {
  tool: string;
  args?: Record<string, any>;
  status: string;
  summary: string;
}

export type TraceEventKind = 'phase' | 'rationale' | 'tool_action' | 'observation' |
  'evidence' | 'suggested_action' | 'approval' | 'execution_result';

export type TraceEventStatus = 'pending' | 'running' | 'completed' | 'failed' |
  'unavailable' | 'awaiting_approval' | 'approved' | 'rejected';

export interface TraceEvent {
  id: string;
  sequence: number;
  phase: string;
  kind: TraceEventKind;
  status: TraceEventStatus;
  started_at?: string | null;
  completed_at?: string | null;
  rationale_summary?: string | null;
  tool?: string | null;
  redacted_args?: Record<string, unknown>;
  observation_summary?: string | null;
  evidence_ids: string[];
}

export interface RcaReport {
  id: string;
  summary: string;
  root_causes: RootCause[];
  suggested_actions: SuggestedAction[];
  missing_data: string[];
  overall_confidence: number;
  agent_thoughts?: string[];
  tool_calls?: ToolCall[];
  trace_events?: TraceEvent[];
  hypotheses?: Hypothesis[];
  created_at: string;
}

export interface RcaRun {
  id: string;
  analysis_version: number;
  state: 'QUEUED' | 'COLLECTING_CONTEXT' | 'ANALYZING' | 'COMPLETED' | 'FAILED' | 'INSUFFICIENT_DATA';
  provider?: string;
  model?: string;
  llm_execution?: LlmExecutionSnapshot | null;
  started_at: string;
  completed_at?: string;
  error_code?: string;
  report?: RcaReport;
  evidences?: Evidence[];
}

export interface NotificationStatusInfo {
  id: string;
  channel: 'TELEGRAM' | 'ONCALL';
  state: 'PENDING' | 'SENDING' | 'SENT' | 'RETRYING' | 'FAILED';
  attempt: number;
  provider_message_id?: string;
  last_error?: string;
  created_at: string;
  updated_at: string;
}

export interface AlertIncidentSummary {
  id: string;
  status: 'OPEN' | 'RECOVERY_PENDING' | 'CLOSED';
  session_id: string;
  recovery_close_after: string | null;
}

export interface AlertDetail extends Alert {
  latest_rca?: RcaRun;
  notifications: NotificationStatusInfo[];
  incident?: AlertIncidentSummary | null;
}

export type ProviderCapability =
  | 'health.check'
  | 'metrics.query_range'
  | 'logs.query_range'
  | 'notify.telegram.send'
  | 'notify.oncall.send';

export interface IntegrationCatalogEntry {
  provider_id: string;
  version: string;
  display_name: string;
  protocol_version: string;
  artifact_digest: string;
  capabilities: ProviderCapability[];
  configuration_schema: Record<string, unknown>;
  secret_fields: string[];
}

export interface IntegrationCatalogResponse {
  items: IntegrationCatalogEntry[];
  total: number;
}

export type IntegrationConnectionStatus = 'UNKNOWN' | 'HEALTHY' | 'UNHEALTHY' | 'DISABLED';

export type IntegrationErrorCategory =
  | 'configuration'
  | 'authorization'
  | 'reachability'
  | 'upstream_availability'
  | 'unknown';

export interface IntegrationConnection {
  connection_id: string;
  provider_id: string;
  display_name: string;
  enabled: boolean;
  status: IntegrationConnectionStatus | string;
  parameters: Record<string, unknown>;
  secrets: Record<string, Record<string, unknown>>;
  last_tested_at: string | null;
  created_at: string;
  updated_at: string;
  last_error_code?: string | null;
  last_error_message?: string | null;
}

export interface IntegrationConnectionRequest {
  connection_id: string;
  provider_id: string;
  display_name: string;
  enabled?: boolean;
  parameters?: Record<string, unknown>;
  encrypted_secrets?: Record<string, EncryptedSecretPayload>;
}

export interface IntegrationConnectionUpdateRequest {
  display_name?: string;
  enabled?: boolean;
  parameters?: Record<string, unknown>;
  encrypted_secrets?: Record<string, EncryptedSecretPayload>;
}

export interface EncryptedSecretPayload {
  key_version: string;
  algorithm: 'AES-256-GCM' | string;
  nonce: string;
  ciphertext: string;
  tag: string;
}

export interface IntegrationBinding {
  capability: ProviderCapability;
  provider_id: string;
  connection_id: string;
  active: boolean;
  updated_at: string;
}

export type IntegrationOperationType = 'INSTALL' | 'UPGRADE' | 'ROLLBACK' | 'DISABLE' | 'TEST_CONNECTION';
export type IntegrationOperationStatus = 'QUEUED' | 'RUNNING' | 'SUCCEEDED' | 'FAILED' | 'CANCELLED';

export interface IntegrationOperationAccepted {
  operation_id: string;
  operation_type: IntegrationOperationType;
  status: IntegrationOperationStatus;
}

export interface IntegrationOperation extends IntegrationOperationAccepted {
  provider_id: string;
  connection_id: string | null;
  target_version: string | null;
  result_metadata: Record<string, unknown>;
  error_code: string | null;
  error_message: string | null;
  created_at: string;
  updated_at: string;
  started_at: string | null;
  completed_at: string | null;
}

export interface IntegrationHealth {
  status: 'healthy' | 'degraded' | 'disabled' | string;
  queued_operations: number;
  installed_providers: number;
  enabled_connections: number;
}

export interface IntegrationAuditEvent {
  event_id: string;
  actor: string;
  action: string;
  resource_type: string;
  resource_id: string;
  operation_id: string | null;
  outcome: string;
  details: Record<string, unknown>;
  created_at: string;
}

export interface IntegrationCollection<T> {
  items: T[];
  total: number;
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
  domain?: LabDomain;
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

export type LabDomain = 'cloud' | 'iot';
export type LabRuntimeKind = 'aiopslab' | 'its_simulator';
export type LabTargetKind = 'application' | 'cabinet' | 'uplink' | 'device' | 'collector';

export interface LabTargetRef {
  kind: LabTargetKind;
  node_id?: string | null;
  device_type?: string | null;
  site_id?: string | null;
  metric?: string | null;
}

export interface LabScenarioExplanation {
  context: string;
  normal_behavior: string;
  injected_change: string;
  expected_sequence: string[];
  evidence_to_watch: string[];
  recovery_steps: string[];
  success_criteria: string[];
}

export interface LabPredictionRef {
  monitor_id?: string | null;
  algorithm: 'robust_linear' | 'predict_linear';
  limit: number;
  horizon_seconds: number;
}

export interface LabScenario {
  suite_id: string;
  scenario_id: string;
  public_metadata: LabScenarioMetadata;
  execution_mode: 'fixture' | 'telemetry';
  signal_family: string;
  log_type?: string | null;
  application_id?: string | null;
  domain?: LabDomain;
  runtime_kind?: LabRuntimeKind;
  target_ref?: LabTargetRef | null;
  explanation?: LabScenarioExplanation | null;
  expected_alert_names?: string[];
  simulator_scenario?: string | null;
  prediction_ref?: LabPredictionRef | null;
}

export interface LabCheckResult {
  key: string;
  met: boolean;
  message: string;
}

export interface LabReadinessResult {
  ready: boolean;
  checks: LabCheckResult[];
}

export interface LabObservedSample {
  key: string;
  value: number | null;
  observed_at: string | null;
  source: string;
  normal: boolean | null;
}

export interface LabObservationSnapshot {
  captured_at: string;
  samples: LabObservedSample[];
  complete: boolean;
  normal: boolean;
}

export interface LabRuntimeReceipt {
  run_id: string;
  generation: string;
  phase: string;
  mutation_attempted: boolean;
  mutation_confirmed: boolean;
  recovery_confirmed: boolean;
  fault_started_at: string | null;
  recovered_at: string | null;
  sim_seconds: number | null;
  failure_code: string | null;
}

export type LabProgressStatus = 'pending' | 'observed' | 'failed' | 'insufficient_data';

export interface LabProgressEvent {
  key: string;
  status: LabProgressStatus;
  at: string | null;
  explanation: string;
  evidence_refs: string[];
}

export interface LabApplication {
  application_id: string;
  display_name: string;
  namespace: string;
  telemetry_source: string;
  frontend: { service: string; port: number };
  services: { service_id: string; aliases: string[] }[];
  signals: Record<string, string>;
  log_type: string;
}

export interface LabApplicationsResponse {
  items: LabApplication[];
  total: number;
}

export interface LabSuitesResponse {
  items: LabSuite[];
  total: number;
}

export interface LabScenariosResponse {
  items: LabScenario[];
  total: number;
}

export interface GoldenSignals {
  request_rate_rps: number | null;
  error_rate_percent: number | null;
  p95_latency_ms: number | null;
  resident_memory_mb: number | null;
  cpu_cores_total?: number | null;
}

export interface ScrapeTarget {
    instance: string;
    job: string;
    namespace?: string | null;
    pod?: string | null;
  health: string;
  scrape_url: string;
  last_scrape: string;
  last_duration_ms: number;
}

export interface MonitoredService {
    name: string;
    type: string;
    namespace?: string;
  port: number | null;
  status: 'UP' | 'DOWN' | 'UNKNOWN';
  scrape_job?: string;
  endpoint: string;
  cpu_cores?: number | null;
  streams_count?: number;
}

export interface DashboardOverviewResponse {
  timestamp: string;
  telemetry_source?: string;
  application_id?: string | null;
  golden_signals: GoldenSignals;
  targets: {
    up_count: number;
    total_count: number;
    items: ScrapeTarget[];
  };
  loki: {
    status: string;
    active_services: string[];
    stream_count: number;
  };
  services: MonitoredService[];
  alerts_summary: {
    total: number;
    firing: number;
    critical: number;
    warning: number;
  };
}

export interface MetricSeries {
  metric: Record<string, string>;
  values: [number, string][];
}

export interface TelemetryQueryRangeResponse {
  status: string;
  query: string;
  start: number;
  end: number;
  step: string;
  result: MetricSeries[];
}

export interface TelemetryLogEntry {
  timestamp: string;
  line: string;
  stream: Record<string, string>;
}

export interface TelemetryLogsResponse {
  status: string;
  query: string;
  count: number;
  items: TelemetryLogEntry[];
}


export interface LabRunReceipt {
  run_id: string;
  accepted: number;
  execution_mode: string;
  message: string;
}

export interface LabReadiness {
  ready: boolean;
  runtime: boolean;
  kubernetes: boolean;
  code: string | null;
}

/** Response shape for GET /api/v1/lab/readiness?domain=&suite_id=&scenario_id=. */
export interface LabScenarioReadiness {
  ready: boolean;
  checks: LabCheckResult[];
}

export interface LabRunObservations {
  baseline: LabObservationSnapshot | null;
  current: LabObservationSnapshot | null;
  recovery: LabObservationSnapshot[];
}

export interface LabPredictionEvidence {
  algorithm: string;
  monitor_id?: string | null;
  config_version?: string | null;
  model_version?: string | null;
  entity_id: string;
  evaluated_at: string;
  data_status?: string | null;
  quality_reason?: string | null;
  observed?: number | null;
  limit: number;
  slope_per_second?: number | null;
  central_eta_seconds?: number | null;
  bound_eta_seconds?: number | null;
  prediction_at_horizon?: number | null;
  prediction_lower?: number | null;
  prediction_upper?: number | null;
  hindcast_origin_count?: number | null;
  hindcast_error_q90?: number | null;
  evidence_ref?: string | null;
}

export interface LabRun {
  run_id: string;
  suite_id: string;
  scenario_id: string;
  domain?: LabDomain;
  runtime_kind?: LabRuntimeKind;
  target_kind?: LabTargetKind | null;
  target_id?: string | null;
  // Cloud-only legacy identity; always a non-empty string for cloud runs
  // today, but nullable server-side for IoT runs (see lab/models.py).
  application_id: string;
  namespace: string;
  affected_node_ids?: string[];
  expected_alert_names?: string[];
  scope_key?: string;
  idempotency_key?: string | null;
  revision?: number;
  hold_for_demo?: boolean;
  demo_hold_seconds?: number;
  telemetry_source: string;
  environment: string;
  execution_mode: string;
  state: string;
  recovery_status: string;
  failure_code?: string | null;
  alert_id?: string | null;
  linked_alert_ids?: string[];
  rca_run_id?: string | null;
  manual_investigation?: boolean;
  manual_hold_seconds?: number;
  recovery_requested?: boolean;
  cleanup_required?: boolean;
  baseline_observation?: LabObservationSnapshot | null;
  current_observation?: LabObservationSnapshot | null;
  recovery_observations?: LabObservationSnapshot[];
  progress_events?: LabProgressEvent[];
  /** Typed, browser-safe additions on top of the legacy fields above. */
  progress?: LabProgressEvent[];
  observations?: LabRunObservations;
  prediction_evidence?: LabPredictionEvidence | null;
  actual_limit_crossed_at?: string | null;
  created_at: string;
  updated_at: string;
  transitions: { state: string; at: string }[];
}

export interface LabRunsResponse {
  items: LabRun[];
  total: number;
  simulator_error?: string;
}

export interface StartLabRunRequest {
  suite_id: string;
  scenario_id: string;
  environment?: string;
  manual_investigation?: boolean;
  idempotency_key?: string;
  hold_for_demo?: boolean;
  demo_hold_seconds?: number;
}

export interface TargetEndpoint {
  name: string;
  port: number;
  gateway_port?: number | null;
  ready: boolean;
  url?: string | null;
}


export interface TargetWorkloadSummary {
  name: string;
  ready: boolean;
}

export interface OperationalTargetSummary {
  target_id: string;
  application_id: string;
  namespace: string;
  observed_state: string;
  observed_at: string | null;
}

export interface TargetTelemetrySourceRef {
  source_id: string;
  prometheus_url: string;
  loki_url: string;
  alertmanager_url: string;
  cluster: string;
}

export interface OperationalTargetContext {
  target_id: string;
  application_id: string;
  cluster: string;
  namespace: string;
  frontend_url: string;
  telemetry_source_id: string;
  service_ids: string[];
  observed_state: string;
  observed_at: string | null;
  target_generation: string;
  allowed_operations: string[];
  workloads?: TargetWorkloadSummary[];
  endpoints?: TargetEndpoint[];
  telemetry_source?: TargetTelemetrySourceRef | null;
}

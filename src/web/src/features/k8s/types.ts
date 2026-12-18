import type { MetricSeries } from '../../api/types';

export type K8sSourceState = 'available' | 'unavailable';

export interface K8sClusterSummary {
  nodes_total: number;
  nodes_ready: number;
  pods_total: number;
  pods_running: number;
  pods_degraded: number;
  pods_pending: number;
  pods_crashloop: number;
  pods_failed: number;
  pods_succeeded: number;
  pods_unknown: number;
  workloads_total: number;
  workloads_ready: number;
  total_restarts: number;
  warning_events_count: number;
  cpu_usage_cores: number | null;
  cpu_allocatable_cores: number | null;
  cpu_utilization_pct: number | null;
  memory_usage_mi: number | null;
  memory_allocatable_mi: number | null;
  memory_utilization_pct: number | null;
}

export interface K8sNodeCapacity {
  name: string;
  ready: boolean;
  roles: string[];
  kubelet_version: string | null;
  cpu_usage_cores: number | null;
  cpu_request_cores: number | null;
  cpu_allocatable_cores: number | null;
  memory_usage_mi: number | null;
  memory_request_mi: number | null;
  memory_allocatable_mi: number | null;
  pods_count: number;
  pods_allocatable: number | null;
  pressure: string[];
}

export interface K8sNamespaceBreakdown {
  namespace: string;
  pods_running: number;
  pods_pending: number;
  pods_failed: number;
  pods_crashloop: number;
  pods_unknown: number;
  total_restarts: number;
  cpu_usage_cores: number | null;
  memory_usage_mi: number | null;
  workloads_ready: number;
  workloads_total: number;
}

export interface K8sRestartingPod {
  name: string;
  namespace: string;
  restarts: number;
  phase: string;
  reason: string | null;
  ready: boolean;
}

export interface K8sPodHealthSummary {
  running: number;
  degraded: number;
  pending: number;
  crashloop: number;
  failed: number;
  succeeded: number;
  unknown: number;
  total: number;
  top_restarting: K8sRestartingPod[];
}

export interface K8sClusterOverviewResponse {
  generated_at: string;
  cluster: string;
  namespace_filter: string | null;
  window_minutes: number;
  namespaces: string[];
  sources: {
    kubernetes_api: K8sSourceState;
    prometheus: K8sSourceState;
    targets: K8sSourceState;
  };
  summary: K8sClusterSummary;
  nodes: K8sNodeCapacity[];
  namespaces_breakdown: K8sNamespaceBreakdown[];
  pod_health: K8sPodHealthSummary;
}

export interface K8sWorkloadItem {
  kind: 'Deployment' | 'StatefulSet' | 'DaemonSet' | string;
  name: string;
  namespace: string;
  replicas: number | null;
  ready_replicas: number | null;
  available_replicas: number | null;
  updated_replicas: number | null;
  status: 'healthy' | 'degraded' | 'failed' | 'unknown';
  images: string[];
  created_at: string | null;
  target_id: string | null;
  pod_count: number;
  restarts: number;
  cpu_usage_cores: number | null;
  memory_usage_mi: number | null;
}

export interface K8sPodContainer {
  name: string | null;
  image: string | null;
  ready: boolean;
  restarts: number;
  state: 'running' | 'waiting' | 'terminated' | 'unknown';
  reason: string | null;
}

export interface K8sPodItem {
  name: string;
  namespace: string;
  phase: string;
  ready: boolean;
  ready_containers: number;
  total_containers: number;
  restarts: number;
  reason: string | null;
  node_name: string | null;
  pod_ip: string | null;
  qos_class: string | null;
  cpu_usage_cores: number | null;
  cpu_request_m: number | null;
  cpu_limit_m: number | null;
  memory_usage_mi: number | null;
  memory_request_mi: number | null;
  memory_limit_mi: number | null;
  started_at: string | null;
  containers: K8sPodContainer[];
}

export interface K8sWorkloadsResponse {
  generated_at: string;
  cluster: string;
  namespaces: string[];
  sources: {
    kubernetes_api: K8sSourceState;
    prometheus: K8sSourceState;
    targets: K8sSourceState;
  };
  workloads: K8sWorkloadItem[];
  pods: K8sPodItem[];
}

export type EventsOverlayMetric = 'cpu' | 'restarts' | 'errors' | 'latency';

export interface K8sOverlayEvent {
  id: string;
  timestamp: string;
  epoch_sec: number;
  type: 'Warning' | 'Normal';
  reason: string;
  message: string;
  namespace: string;
  involved_kind: string;
  involved_name: string;
  count: number;
  source: 'kubernetes' | 'alertmanager';
}

export interface K8sEventsOverlayResponse {
  generated_at: string;
  window_minutes: number;
  start: number;
  end: number;
  sources: {
    kubernetes_api: K8sSourceState;
    prometheus: K8sSourceState;
    alertmanager: K8sSourceState;
  };
  metric_overlay: {
    metric: EventsOverlayMetric;
    label: string;
    unit: string;
    query: string;
    start: number;
    end: number;
    step: string;
    series: MetricSeries[];
  };
  summary: {
    total: number;
    warning: number;
    normal: number;
  };
  events: K8sOverlayEvent[];
}

export interface K8sPodLogsResponse {
  pod_name: string;
  namespace: string;
  container: string | null;
  previous: boolean;
  source: 'kubernetes_api' | 'loki' | 'unavailable';
  lines: string[];
}

export interface K8sTraceSpan {
  span_id: string;
  parent_span_id: string | null;
  depth: number;
  service: string;
  operation: string;
  kind: string;
  start_offset_ms: number;
  duration_ms: number;
  self_time_ms: number;
  error: boolean;
  status_message: string;
  started_at: string | null;
  namespace: string | null;
  application_id: string | null;
  critical_path: boolean;
  has_children: boolean;
}

export interface K8sTraceWaterfall {
  trace_id: string;
  root_service: string;
  root_operation: string;
  started_at: string | null;
  duration_ms: number;
  span_count: number;
  error_count: number;
  services: string[];
  spans: K8sTraceSpan[];
}

export interface K8sTracesResponse {
  generated_at: string;
  duration_minutes: number;
  source: 'tempo' | 'unavailable';
  total: number;
  items: K8sTraceWaterfall[];
}

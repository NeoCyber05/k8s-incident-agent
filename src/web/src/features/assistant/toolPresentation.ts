const TOOL_LABELS: Record<string, string> = {
  query_prometheus: 'Prometheus metrics',
  query_prometheus_metric: 'Prometheus metrics',
  query_loki: 'Loki logs',
  query_loki_logs: 'Loki logs',
  search_runbooks: 'Kho runbook',
  inspect_lab_runs: 'Phiên vận hành',
  inspect_kubernetes_workloads: 'Tải Kubernetes',
  inspect_kubernetes_events: 'Sự kiện Kubernetes',
  inspect_kubernetes_service: 'Service Kubernetes',
  inspect_active_alerts: 'Cảnh báo đang kích hoạt',
  query_traces: 'Traces',
  load_skill: 'Nạp playbook',
};

export function toolLabel(name: string): string {
  return TOOL_LABELS[name] ?? name.replace(/_/g, ' ');
}

export function toolStatusLabel(status: string): string {
  switch (status) {
    case 'running': return 'Đang truy vấn';
    case 'success': return 'Hoàn tất';
    case 'empty': return 'Không có dữ liệu';
    case 'timeout': return 'Quá thời gian';
    case 'error': return 'Truy vấn thất bại';
    default: return status;
  }
}

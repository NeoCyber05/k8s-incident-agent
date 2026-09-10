const TOOL_LABELS: Record<string, string> = {
  query_prometheus: 'Prometheus metrics',
  query_prometheus_metric: 'Prometheus metrics',
  query_loki: 'Loki logs',
  query_loki_logs: 'Loki logs',
  search_runbooks: 'Kho runbook',
  inspect_lab_runs: 'Phiên mô phỏng',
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

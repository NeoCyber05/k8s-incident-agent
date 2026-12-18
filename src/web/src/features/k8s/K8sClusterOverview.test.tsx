import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { K8sClusterOverview } from './K8sClusterOverview';
import { WorkloadsPage } from './WorkloadsPage';
import * as k8sApi from './api';

vi.mock('./api', async () => {
  const actual = await vi.importActual<typeof k8sApi>('./api');
  return {
    ...actual,
    fetchK8sClusterOverview: vi.fn(),
    fetchK8sEventsOverlay: vi.fn(),
    fetchK8sTraces: vi.fn(),
    fetchK8sWorkloads: vi.fn(),
    fetchK8sPodLogs: vi.fn(),
  };
});

function renderWithProviders(ui: React.ReactElement, initialRoute = '/dashboard') {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[initialRoute]}>{ui}</MemoryRouter>
    </QueryClientProvider>,
  );
}

const mockOverview = {
  generated_at: '2026-12-07T10:00:00Z',
  cluster: 'kind-kind',
  namespace_filter: null,
  window_minutes: 15,
  namespaces: ['test-hotel-reservation', 'observe'],
  sources: {
    kubernetes_api: 'available' as const,
    prometheus: 'available' as const,
    targets: 'available' as const,
  },
  summary: {
    nodes_total: 2,
    nodes_ready: 2,
    pods_total: 10,
    pods_running: 8,
    pods_degraded: 0,
    pods_pending: 1,
    pods_crashloop: 1,
    pods_failed: 0,
    pods_succeeded: 0,
    pods_unknown: 0,
    workloads_total: 5,
    workloads_ready: 4,
    total_restarts: 7,
    warning_events_count: 3,
    cpu_usage_cores: 1.6,
    cpu_allocatable_cores: 8.0,
    cpu_utilization_pct: 20.0,
    memory_usage_mi: 2048.0,
    memory_allocatable_mi: 16384.0,
    memory_utilization_pct: 12.5,
  },
  nodes: [
    {
      name: 'kind-control-plane',
      ready: true,
      roles: ['control-plane'],
      kubelet_version: 'v1.29.2',
      cpu_usage_cores: 0.6,
      cpu_request_cores: 0.5,
      cpu_allocatable_cores: 4.0,
      memory_usage_mi: 1024,
      memory_request_mi: 768,
      memory_allocatable_mi: 8192,
      pods_count: 4,
      pods_allocatable: 110,
      pressure: [],
    },
    {
      name: 'kind-worker',
      ready: true,
      roles: ['worker'],
      kubelet_version: 'v1.29.2',
      cpu_usage_cores: 1.0,
      cpu_request_cores: 0.8,
      cpu_allocatable_cores: 4.0,
      memory_usage_mi: 1024,
      memory_request_mi: 1024,
      memory_allocatable_mi: 8192,
      pods_count: 6,
      pods_allocatable: 110,
      pressure: [],
    },
  ],
  namespaces_breakdown: [
    {
      namespace: 'test-hotel-reservation',
      pods_running: 6,
      pods_pending: 1,
      pods_failed: 0,
      pods_crashloop: 1,
      pods_unknown: 0,
      total_restarts: 7,
      cpu_usage_cores: 1.1,
      memory_usage_mi: 1400,
      workloads_ready: 3,
      workloads_total: 4,
    },
  ],
  pod_health: {
    running: 8,
    degraded: 0,
    pending: 1,
    crashloop: 1,
    failed: 0,
    succeeded: 0,
    unknown: 0,
    total: 10,
    top_restarting: [
      {
        name: 'geo-7d98c4-ab12c',
        namespace: 'test-hotel-reservation',
        restarts: 7,
        phase: 'Running',
        reason: 'CrashLoopBackOff',
        ready: false,
      },
    ],
  },
};

const mockEvents = {
  generated_at: '2026-12-07T10:00:00Z',
  window_minutes: 30,
  start: 1796635800,
  end: 1796637600,
  sources: {
    kubernetes_api: 'available' as const,
    prometheus: 'available' as const,
    alertmanager: 'available' as const,
  },
  metric_overlay: {
    metric: 'cpu' as const,
    label: 'CPU cụm (cores)',
    unit: 'cores',
    query: 'sum(rate(container_cpu_usage_seconds_total[2m]))',
    start: 1796635800,
    end: 1796637600,
    step: '15s',
    series: [
      {
        metric: {},
        values: [
          [1796635800, '1.2'],
          [1796636700, '1.8'],
          [1796637600, '1.5'],
        ] as [number, string][],
      },
    ],
  },
  summary: { total: 1, warning: 1, normal: 0 },
  events: [
    {
      id: 'k8s-evt-1',
      timestamp: '2026-12-07T09:45:00Z',
      epoch_sec: 1796636700,
      type: 'Warning' as const,
      reason: 'BackOff',
      message: 'Back-off restarting failed container geo',
      namespace: 'test-hotel-reservation',
      involved_kind: 'Pod',
      involved_name: 'geo-7d98c4-ab12c',
      count: 7,
      source: 'kubernetes' as const,
    },
  ],
};

const mockTraces = {
  generated_at: '2026-12-07T10:00:00Z',
  duration_minutes: 15,
  source: 'tempo' as const,
  total: 1,
  items: [
    {
      trace_id: 'abcdef1234567890abcdef1234567890',
      root_service: 'frontend',
      root_operation: 'GET /hotels',
      started_at: '2026-12-07T09:59:00Z',
      duration_ms: 240.0,
      span_count: 2,
      error_count: 1,
      services: ['frontend', 'geo'],
      spans: [
        {
          span_id: '1111111111111111',
          parent_span_id: null,
          depth: 0,
          service: 'frontend',
          operation: 'GET /hotels',
          kind: 'server',
          start_offset_ms: 0,
          duration_ms: 240.0,
          self_time_ms: 60.0,
          error: true,
          status_message: 'HTTP 500',
          started_at: '2026-12-07T09:59:00Z',
          namespace: 'test-hotel-reservation',
          application_id: 'hotel-reservation',
          critical_path: true,
          has_children: true,
        },
        {
          span_id: '2222222222222222',
          parent_span_id: '1111111111111111',
          depth: 1,
          service: 'geo',
          operation: 'Nearby',
          kind: 'client',
          start_offset_ms: 40.0,
          duration_ms: 180.0,
          self_time_ms: 180.0,
          error: true,
          status_message: 'timeout',
          started_at: '2026-12-07T09:59:00.040Z',
          namespace: 'test-hotel-reservation',
          application_id: 'hotel-reservation',
          critical_path: true,
          has_children: false,
        },
      ],
    },
  ],
};

describe('K8sClusterOverview & WorkloadsPage', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(k8sApi.fetchK8sClusterOverview).mockResolvedValue(mockOverview);
    vi.mocked(k8sApi.fetchK8sEventsOverlay).mockResolvedValue(mockEvents);
    vi.mocked(k8sApi.fetchK8sTraces).mockResolvedValue(mockTraces);
    vi.mocked(k8sApi.fetchK8sWorkloads).mockResolvedValue({
      generated_at: '2026-12-07T10:00:00Z',
      cluster: 'kind-kind',
      namespaces: ['test-hotel-reservation'],
      sources: mockOverview.sources,
      workloads: [
        {
          kind: 'Deployment',
          name: 'geo',
          namespace: 'test-hotel-reservation',
          replicas: 1,
          ready_replicas: 0,
          available_replicas: 0,
          updated_replicas: 1,
          status: 'failed',
          images: ['hotel/geo:v1'],
          created_at: '2026-12-07T09:00:00Z',
          target_id: 'hotel-reservation',
          pod_count: 1,
          restarts: 7,
          cpu_usage_cores: 0.12,
          memory_usage_mi: 140,
        },
      ],
      pods: [
        {
          name: 'geo-7d98c4-ab12c',
          namespace: 'test-hotel-reservation',
          phase: 'Running',
          ready: false,
          ready_containers: 0,
          total_containers: 1,
          restarts: 7,
          reason: 'CrashLoopBackOff',
          node_name: 'kind-worker',
          pod_ip: '10.244.0.21',
          qos_class: 'Burstable',
          cpu_usage_cores: 0.12,
          cpu_request_m: 200,
          cpu_limit_m: 500,
          memory_usage_mi: 140,
          memory_request_mi: 128,
          memory_limit_mi: 256,
          started_at: '2026-12-07T09:00:00Z',
          containers: [
            {
              name: 'geo',
              image: 'hotel/geo:v1',
              ready: false,
              restarts: 7,
              state: 'waiting',
              reason: 'CrashLoopBackOff',
            },
          ],
        },
      ],
    });
    vi.mocked(k8sApi.fetchK8sPodLogs).mockResolvedValue({
      pod_name: 'geo-7d98c4-ab12c',
      namespace: 'test-hotel-reservation',
      container: null,
      previous: false,
      source: 'kubernetes_api',
      lines: ['ERROR mongo connection refused'],
    });
  });

  afterEach(() => {
    cleanup();
  });

  it('renders cluster summary, Capacity, Pod Health, Events Overlay and switches to Trace Waterfall', async () => {
    renderWithProviders(<K8sClusterOverview />);

    expect(await screen.findByText('Tổng quan cụm Kubernetes')).toBeInTheDocument();
    expect(await screen.findByText('Năng lực tài nguyên (Capacity)')).toBeInTheDocument();
    expect(screen.getByText('Sức khỏe Pod (Pod Health)')).toBeInTheDocument();
    expect(await screen.findByText('Back-off restarting failed container geo')).toBeInTheDocument();
    expect(screen.getByText('geo-7d98c4-ab12c')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('tab', { name: /trace waterfall/i }));
    expect(await screen.findByText('Trace Waterfall (Grafana Tempo)')).toBeInTheDocument();
    expect(await screen.findByText('Nearby')).toBeInTheDocument();
  });

  it('renders WorkloadsPage and opens PeekPanel with pod tail logs on workload click', async () => {
    renderWithProviders(<WorkloadsPage />, '/workloads');

    expect(await screen.findByRole('heading', { name: 'Workloads K8s' })).toBeInTheDocument();
    const rowText = await screen.findByText('geo');
    fireEvent.click(rowText);

    expect(await screen.findByText(/ERROR mongo connection refused/)).toBeInTheDocument();
  });
});

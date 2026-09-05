import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { DashboardPage } from './DashboardPage';
import * as api from './api';
import type { DashboardOverviewResponse } from '../../api/types';

vi.mock('./api', () => ({
  fetchDashboardOverview: vi.fn(),
  fetchCanonicalSignalRange: vi.fn().mockResolvedValue({ status: 'success', result: [] }),
  fetchTelemetryQueryRange: vi.fn().mockResolvedValue({
    status: 'success',
    data: {
      resultType: 'matrix',
      result: [
        {
          metric: {},
          values: [
            [1725426000, '12.0'],
            [1725426060, '14.5'],
          ],
        },
      ],
    },
  }),
  fetchTelemetryLogs: vi.fn().mockResolvedValue({
    status: 'success',
    data: {
      resultType: 'streams',
      result: [],
    },
  }),
}));

vi.mock('../lab/api', () => ({
  fetchLabApplications: vi.fn().mockResolvedValue({
    items: [
      { application_id: 'hotel-reservation', display_name: 'Hotel Reservation', namespace: 'test-hotel-reservation', telemetry_source: 'aiopslab-cluster', frontend: { service: 'frontend', port: 5000 }, services: [], signals: {}, log_type: 'application_json' },
      { application_id: 'social-network', display_name: 'Social Network', namespace: 'test-social-network', telemetry_source: 'aiopslab-cluster', frontend: { service: 'nginx-thrift', port: 8080 }, services: [], signals: {}, log_type: 'application_json' },
    ],
    total: 2,
  }),
}));

function renderWithClient(ui: React.ReactElement) {
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: {
        retry: false,
      },
    },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      {ui}
    </QueryClientProvider>
  );
}

describe('DashboardPage', () => {
  const mockOverviewData: DashboardOverviewResponse = {
    timestamp: '2026-09-04T05:00:00Z',
    golden_signals: {
      request_rate_rps: 14.5,
      error_rate_percent: 0.2,
      p95_latency_ms: 45.0,
      resident_memory_mb: 128.5,
    },
    targets: {
      total_count: 1,
      up_count: 1,
      items: [
        {
          job: 'sample-service',
          instance: 'sample-service:8001',
          health: 'up',
          scrape_url: 'http://sample-service:8001/metrics',
          last_scrape: '2026-09-04T05:00:00Z',
          last_duration_ms: 1.2,
        },
      ],
    },
    services: [
      {
        name: 'sample-service',
        type: 'FastAPI Microservice',
        port: 8001,
        status: 'UP',
        scrape_job: 'sample-service',
        endpoint: 'http://localhost:8001',
      },
    ],
    alerts_summary: {
      total: 0,
      firing: 0,
      critical: 0,
      warning: 0,
    },
    loki: {
      status: 'UP',
      active_services: ['sample-service'],
      stream_count: 1,
    },
  };

  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('renders initial dashboard structure', () => {
    vi.mocked(api.fetchDashboardOverview).mockReturnValue(new Promise(() => {}));
    renderWithClient(<DashboardPage />);
    expect(screen.getByText(/Observability Dashboard/i)).toBeInTheDocument();
  });

  it('renders system metrics and subtabs once loaded', async () => {
    vi.mocked(api.fetchDashboardOverview).mockResolvedValue(mockOverviewData);
    renderWithClient(<DashboardPage />);

    await waitFor(() => {
      expect(screen.getByText(/Observability Dashboard/i)).toBeInTheDocument();
    });

    // Check KPI metrics
    expect(screen.getByText('Throughput (RPS)')).toBeInTheDocument();
    expect(screen.getByText('5xx Error Ratio')).toBeInTheDocument();
    expect(screen.getByText('p95 Latency')).toBeInTheDocument();
    expect(screen.getByText('Prometheus Targets')).toBeInTheDocument();
    expect(screen.getByText('Active Incidents')).toBeInTheDocument();

    // Check navigation tabs
    expect(screen.getByRole('button', { name: /Metrics & Services/i })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /PromQL Studio/i })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Loki Logs/i })).toBeInTheDocument();
  });

  it('scopes overview to the selected AIOpsLab application', async () => {
    vi.mocked(api.fetchDashboardOverview).mockResolvedValue(mockOverviewData);
    renderWithClient(<DashboardPage />);
    await screen.findByRole('option', { name: 'Social Network' });
    const select = screen.getByRole('combobox', { name: 'Ứng dụng' });
    fireEvent.change(select, { target: { value: 'social-network' } });
    await waitFor(() => expect(api.fetchDashboardOverview).toHaveBeenLastCalledWith({
      applicationId: 'social-network', sourceId: 'aiopslab-cluster',
    }));
  });
});

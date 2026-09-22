import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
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

function renderDashboard(ui: React.ReactElement = <DashboardPage />) {
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: {
        retry: false,
      },
    },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter>{ui}</MemoryRouter>
    </QueryClientProvider>,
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

  it('renders the operational overview heading while data is pending', () => {
    vi.mocked(api.fetchDashboardOverview).mockReturnValue(new Promise(() => {}));
    renderDashboard();
    expect(screen.getByRole('heading', { name: 'Tổng quan vận hành' })).toBeInTheDocument();
  });

  it('renders incident pressure, telemetry work surface, and critical deep-link', async () => {
    vi.mocked(api.fetchDashboardOverview).mockResolvedValue({
      ...mockOverviewData,
      alerts_summary: { total: 3, firing: 2, critical: 1, warning: 1 },
    });
    renderDashboard();

    expect(await screen.findByRole('heading', { name: 'Tổng quan vận hành' })).toBeInTheDocument();
    expect(await screen.findByRole('link', { name: /xem sự cố nghiêm trọng/i })).toHaveAttribute(
      'href',
      '/?severity=critical&status=FIRING',
    );
    expect(screen.getByRole('region', { name: 'Áp lực sự cố' })).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Tín hiệu telemetry' })).toBeInTheDocument();
  });

  it('keeps the compact status strip to at most four summary items', async () => {
    vi.mocked(api.fetchDashboardOverview).mockResolvedValue({
      ...mockOverviewData,
      alerts_summary: { total: 3, firing: 2, critical: 1, warning: 1 },
    });
    renderDashboard();

    await screen.findByRole('region', { name: 'Áp lực sự cố' });

    const summaryItems = document.querySelectorAll('.status-summary-item');
    expect(summaryItems.length).toBeGreaterThan(0);
    expect(summaryItems.length).toBeLessThanOrEqual(4);
    expect(document.querySelectorAll('.kpi-box').length).toBe(0);
    expect(screen.queryByText('Throughput (RPS)')).not.toBeInTheDocument();
    expect(screen.queryByText('Active Incidents')).not.toBeInTheDocument();
  });

  it('links firing and warning counts into filtered incident routes', async () => {
    vi.mocked(api.fetchDashboardOverview).mockResolvedValue({
      ...mockOverviewData,
      alerts_summary: { total: 3, firing: 2, critical: 1, warning: 1 },
    });
    renderDashboard();

    await screen.findByRole('region', { name: 'Áp lực sự cố' });

    expect(screen.getByRole('link', { name: /sự cố đang xảy ra/i })).toHaveAttribute(
      'href',
      '/?status=FIRING',
    );
    expect(screen.getByRole('link', { name: /sự cố cảnh báo/i })).toHaveAttribute(
      'href',
      '/?severity=warning&status=FIRING',
    );
  });

  it('shows an empty state when the system is quiet', async () => {
    vi.mocked(api.fetchDashboardOverview).mockResolvedValue(mockOverviewData);
    renderDashboard();

    const pressure = await screen.findByRole('region', { name: 'Áp lực sự cố' });
    expect(within(pressure).getByRole('status')).toHaveAttribute('data-state', 'empty');
    expect(within(pressure).getByText(/không có sự cố ưu tiên/i)).toBeInTheDocument();
  });

  it('shows unavailable telemetry when the source is down', async () => {
    vi.mocked(api.fetchDashboardOverview).mockResolvedValue({
      ...mockOverviewData,
      loki: { status: 'DOWN', active_services: [], stream_count: 0 },
    });
    renderDashboard();

    await screen.findByRole('region', { name: 'Áp lực sự cố' });

    const telemetry = screen.getByRole('region', { name: 'Tín hiệu telemetry' });
    expect(within(telemetry).getByRole('status')).toHaveAttribute('data-state', 'unavailable');
  });

  it('shows a fetch error with retry', async () => {
    vi.mocked(api.fetchDashboardOverview).mockRejectedValue(new Error('overview failed'));
    renderDashboard();

    expect(await screen.findByRole('alert')).toHaveAttribute('data-state', 'error');
    const retry = screen.getByRole('button', { name: /thử lại/i });
    retry.focus();
    expect(retry).toHaveFocus();
  });

  it('does not use an em dash as a stand-in for missing or zero values', async () => {
    vi.mocked(api.fetchDashboardOverview).mockResolvedValue({
      ...mockOverviewData,
      services: [
        ...mockOverviewData.services,
        {
          name: 'geo',
          type: 'Go',
          port: 8080,
          status: 'UP',
          endpoint: 'http://localhost:8080',
        },
      ],
    });
    renderDashboard();

    await screen.findByText('geo');
    expect(screen.getByText('geo')).toBeInTheDocument();
    expect(screen.queryByText('—')).not.toBeInTheDocument();
    expect(screen.queryByText('–')).not.toBeInTheDocument();
  });

  it('keeps telemetry explorers below the operational overview', async () => {
    vi.mocked(api.fetchDashboardOverview).mockResolvedValue(mockOverviewData);
    renderDashboard();

    const pressure = await screen.findByRole('region', { name: 'Áp lực sự cố' });
    const telemetry = screen.getByRole('region', { name: 'Tín hiệu telemetry' });
    expect(pressure.compareDocumentPosition(telemetry) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();

    expect(within(telemetry).getByRole('button', { name: /số liệu & dịch vụ/i })).toBeInTheDocument();
    expect(within(telemetry).getByRole('button', { name: /promql/i })).toBeInTheDocument();
    expect(within(telemetry).getByRole('button', { name: /nhật ký loki/i })).toBeInTheDocument();

    const promqlTab = within(telemetry).getByRole('button', { name: /promql/i });
    promqlTab.focus();
    expect(promqlTab).toHaveFocus();
    fireEvent.click(promqlTab);
    expect(screen.getByPlaceholderText(/promql/i)).toBeInTheDocument();

    fireEvent.click(within(telemetry).getByRole('button', { name: /nhật ký loki/i }));
    expect(screen.getByLabelText(/dịch vụ/i)).toBeInTheDocument();
  });

  it('scopes overview to the selected AIOpsLab application', async () => {
    vi.mocked(api.fetchDashboardOverview).mockResolvedValue(mockOverviewData);
    renderDashboard();
    await screen.findByRole('option', { name: 'Social Network' });
    const select = screen.getByRole('combobox', { name: 'Ứng dụng' });
    fireEvent.change(select, { target: { value: 'social-network' } });
    await waitFor(() => expect(api.fetchDashboardOverview).toHaveBeenLastCalledWith({
      applicationId: 'social-network', sourceId: 'aiopslab-cluster',
    }));
  });
});

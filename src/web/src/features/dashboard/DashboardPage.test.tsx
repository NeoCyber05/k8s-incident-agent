import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { DashboardPage } from './DashboardPage';
import * as api from './api';
import type { DashboardOverviewResponse } from '../../api/types';
import { forecastState, powerOutageIncident, topologyFixture } from '../livemap/fixtures';
import { ItsModuleDisabledError } from '../livemap/api';

vi.mock('./api', () => ({
  fetchDashboardOverview: vi.fn(),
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

const { mockIncidentSummary, fetchIncidentSummary } = vi.hoisted(() => {
  const summary = {
    open_count: 2,
    critical_count: 1,
    recovery_pending_count: 0,
    closed_count: 1,
  };
  return {
    mockIncidentSummary: summary,
    fetchIncidentSummary: vi.fn().mockResolvedValue(summary),
  };
});

vi.mock('../incidents/api', () => ({
  fetchIncidentSummary,
  incidentKeys: {
    all: ['incidents'] as const,
    summary: () => ['incidents', 'summary'] as const,
  },
}));

const { itsApi } = vi.hoisted(() => ({
  itsApi: {
    fetchItsTopology: vi.fn(),
    fetchItsFieldState: vi.fn(),
    fetchItsCorridors: vi.fn(),
    fetchItsActiveIncidents: vi.fn(),
  },
}));

vi.mock('../livemap/api', async () => {
  const actual = await vi.importActual<typeof import('../livemap/api')>('../livemap/api');
  return { ...actual, ...itsApi };
});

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
    fetchIncidentSummary.mockResolvedValue(mockIncidentSummary);
    itsApi.fetchItsTopology.mockResolvedValue({ nodes: topologyFixture });
    itsApi.fetchItsFieldState.mockResolvedValue(forecastState);
    itsApi.fetchItsCorridors.mockResolvedValue({
      corridors: [
        { id: 'truong-chinh', name: 'Trường Chinh', sites: ['nga-tu-so', 'nga-tu-vong'] },
        { id: 'tay-son', name: 'Tây Sơn', sites: ['nga-tu-so'] },
      ],
    });
    itsApi.fetchItsActiveIncidents.mockResolvedValue({ incidents: [{ ...powerOutageIncident, predictive: true }] });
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
    expect(await screen.findByRole('link', { name: /sự cố mức nghiêm trọng/i })).toHaveAttribute(
      'href',
      '/?severity=critical',
    );
    expect(screen.getByRole('region', { name: 'Áp lực sự cố' })).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Hạ tầng giao thông' })).toBeInTheDocument();
    expect(screen.getByText(/nhiều cảnh báo có thể liên quan đến một sự cố/i)).toBeInTheDocument();
  });

  it('keeps the compact status strip to at most four summary items and does not duplicate counts', async () => {
    vi.mocked(api.fetchDashboardOverview).mockResolvedValue({
      ...mockOverviewData,
      alerts_summary: { total: 3, firing: 2, critical: 1, warning: 1 },
    });
    renderDashboard();

    await screen.findByRole('link', { name: /sự cố mức nghiêm trọng/i });

    expect(document.querySelectorAll('.status-summary-item')).toHaveLength(0);
    expect(document.querySelectorAll('.kpi-box').length).toBe(0);
    expect(screen.queryByText('Throughput (RPS)')).not.toBeInTheDocument();
    expect(screen.queryByText('Active Incidents')).not.toBeInTheDocument();

    expect(within(screen.getByRole('region', { name: 'Áp lực sự cố' })).getAllByText('Nghiêm trọng')).toHaveLength(1);
  });

  it('links open and critical counts into filtered incident routes', async () => {
    vi.mocked(api.fetchDashboardOverview).mockResolvedValue({
      ...mockOverviewData,
      alerts_summary: { total: 3, firing: 2, critical: 1, warning: 1 },
    });
    renderDashboard();

    await screen.findByRole('link', { name: /sự cố đang mở/i });

    expect(screen.getByRole('link', { name: /sự cố đang mở/i })).toHaveAttribute(
      'href',
      '/?status=OPEN',
    );
    expect(screen.getByRole('link', { name: /sự cố mức nghiêm trọng/i })).toHaveAttribute(
      'href',
      '/?severity=critical',
    );
  });

  it('shows an empty state when the system is quiet', async () => {
    fetchIncidentSummary.mockResolvedValue({
      open_count: 0,
      critical_count: 0,
      recovery_pending_count: 0,
      closed_count: 0,
    });
    vi.mocked(api.fetchDashboardOverview).mockResolvedValue(mockOverviewData);
    renderDashboard();

    const pressure = screen.getByRole('region', { name: 'Áp lực sự cố' });
    expect(await within(pressure).findByText(/chưa có sự cố đang mở/i)).toBeInTheDocument();
  });

  it('keeps alert and incident counts distinct when alerts are firing without an open incident', async () => {
    fetchIncidentSummary.mockResolvedValue({ open_count: 0, critical_count: 0, recovery_pending_count: 0, closed_count: 0 });
    vi.mocked(api.fetchDashboardOverview).mockResolvedValue({ ...mockOverviewData, alerts_summary: { total: 29, firing: 29, critical: 26, warning: 3 } });
    renderDashboard();
    const incidents = screen.getByRole('region', { name: 'Áp lực sự cố' });
    const alerts = screen.getByRole('region', { name: 'Cảnh báo kỹ thuật' });
    expect(await within(incidents).findByRole('link', { name: '0 sự cố đang mở' })).toBeInTheDocument();
    expect(await within(alerts).findByText('29')).toBeInTheDocument();
    expect(within(alerts).getByRole('link', { name: /xem cảnh báo/i })).toHaveAttribute('href', '/alerts?status=FIRING');
  });

  it('does not show zero incidents when the incident summary is unavailable', async () => {
    fetchIncidentSummary.mockRejectedValue(new Error('summary unavailable'));
    vi.mocked(api.fetchDashboardOverview).mockResolvedValue(mockOverviewData);
    renderDashboard();
    const incidents = await screen.findByRole('region', { name: 'Áp lực sự cố' });
    expect(await within(incidents).findByRole('alert')).toHaveTextContent(/chưa lấy được tình trạng sự cố/i);
    expect(within(incidents).queryByRole('link', { name: /0 sự cố đang mở/i })).not.toBeInTheDocument();
  });

  it('shows unavailable telemetry when the source is down', async () => {
    vi.mocked(api.fetchDashboardOverview).mockResolvedValue({
      ...mockOverviewData,
      loki: { status: 'DOWN', active_services: [], stream_count: 0 },
    });
    renderDashboard();

    const telemetry = screen.getByRole('region', { name: 'Hạ tầng giao thông' });
    await waitFor(() => {
      const states = within(telemetry).getAllByRole('status');
      expect(states.some((el) => el.getAttribute('data-state') === 'unavailable')).toBe(true);
    });
  });

  it('shows a fetch error with retry', async () => {
    vi.mocked(api.fetchDashboardOverview).mockRejectedValue(new Error('overview failed'));
    renderDashboard();

    expect(await within(screen.getByRole('region', { name: 'Cảnh báo kỹ thuật' })).findByRole('alert')).toHaveTextContent(/không tải được cảnh báo/i);
    const retry = screen.getByRole('button', { name: /thử lại/i });
    retry.focus();
    expect(retry).toHaveFocus();
  });

  it('keeps telemetry explorers below the operational overview', async () => {
    vi.mocked(api.fetchDashboardOverview).mockResolvedValue(mockOverviewData);
    renderDashboard();

    const pressure = await screen.findByRole('region', { name: 'Áp lực sự cố' });
    const telemetry = screen.getByRole('region', { name: 'Hạ tầng giao thông' });
    expect(pressure.compareDocumentPosition(telemetry) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();

    expect(within(telemetry).getByRole('button', { name: /tổng quan its/i })).toBeInTheDocument();
    expect(within(telemetry).getByRole('button', { name: /promql/i })).toBeInTheDocument();
    expect(within(telemetry).getByRole('button', { name: /nhật ký loki/i })).toBeInTheDocument();

    const promqlTab = within(telemetry).getByRole('button', { name: /promql/i });
    promqlTab.focus();
    expect(promqlTab).toHaveFocus();
    fireEvent.click(promqlTab);
    expect(screen.getByPlaceholderText(/promql/i)).toBeInTheDocument();
    expect(screen.getByRole('combobox', { name: 'Khoảng thời gian' })).toHaveValue('15');

    fireEvent.click(within(telemetry).getByRole('button', { name: /nhật ký loki/i }));
    expect(screen.getByLabelText(/dịch vụ/i)).toBeInTheDocument();
  });

  it('no longer offers AIOpsLab applications and loads overview without app scope', async () => {
    vi.mocked(api.fetchDashboardOverview).mockResolvedValue(mockOverviewData);
    renderDashboard();
    await screen.findByRole('list', { name: 'Trạng thái thiết bị' });
    expect(screen.queryByRole('combobox', { name: 'Ứng dụng' })).not.toBeInTheDocument();
    expect(screen.queryByText(/hotel reservation|social network/i)).not.toBeInTheDocument();
    expect(api.fetchDashboardOverview).toHaveBeenCalledWith();
  });

  it('renders ITS field health and filters by corridor', async () => {
    vi.mocked(api.fetchDashboardOverview).mockResolvedValue(mockOverviewData);
    renderDashboard();
    const health = await screen.findByLabelText('Điểm sức khỏe trung bình');
    expect(health).toHaveTextContent('6 thiết bị');
    expect(screen.queryByText('—')).not.toBeInTheDocument();
    expect(screen.queryByText('–')).not.toBeInTheDocument();

    await screen.findByRole('option', { name: 'Tây Sơn' });
    fireEvent.change(screen.getByRole('combobox', { name: 'Tuyến' }), { target: { value: 'tay-son' } });
    expect(screen.getByLabelText('Điểm sức khỏe trung bình')).toHaveTextContent('4 thiết bị');
    expect(screen.getByRole('region', { name: 'Theo site' })).toBeInTheDocument();
  });

  it('counts predictive ITS incidents in the incident card', async () => {
    vi.mocked(api.fetchDashboardOverview).mockResolvedValue(mockOverviewData);
    renderDashboard();
    const pressure = screen.getByRole('region', { name: 'Áp lực sự cố' });
    expect(await within(pressure).findByRole('link', { name: '1 sự cố dự báo' })).toHaveAttribute('href', '/map');
  });

  it('explains when the ITS module is disabled', async () => {
    itsApi.fetchItsTopology.mockRejectedValue(new ItsModuleDisabledError());
    vi.mocked(api.fetchDashboardOverview).mockResolvedValue(mockOverviewData);
    renderDashboard();
    const region = screen.getByRole('region', { name: 'Hạ tầng giao thông' });
    expect(await within(region).findByText('Module ITS chưa bật')).toBeInTheDocument();
  });
});

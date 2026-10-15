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
    localStorage.clear();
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
    expect(within(telemetry).getByRole('button', { name: /chỉ số/i })).toBeInTheDocument();
    expect(within(telemetry).getByRole('button', { name: /nhật ký/i })).toBeInTheDocument();
    expect(within(telemetry).queryByText(/promql|loki/i)).not.toBeInTheDocument();

    const metricsTab = within(telemetry).getByRole('button', { name: /chỉ số/i });
    metricsTab.focus();
    expect(metricsTab).toHaveFocus();
    fireEvent.click(metricsTab);
    expect(screen.getByPlaceholderText(/biểu thức truy vấn/i)).toBeInTheDocument();
    expect(screen.getByRole('combobox', { name: 'Khoảng thời gian' })).toHaveValue('15');

    fireEvent.click(within(telemetry).getByRole('button', { name: /nhật ký/i }));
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

  it('renders ITS field health grouped by intersection without a corridor filter', async () => {
    vi.mocked(api.fetchDashboardOverview).mockResolvedValue(mockOverviewData);
    renderDashboard();
    const health = await screen.findByLabelText('Điểm sức khỏe trung bình');
    expect(health).toHaveTextContent('6 thiết bị');
    expect(screen.queryByText('—')).not.toBeInTheDocument();
    expect(screen.queryByText('–')).not.toBeInTheDocument();
    expect(screen.queryByRole('combobox', { name: 'Tuyến' })).not.toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Theo nút giao' })).toBeInTheDocument();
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

  it('persists panel choices and restores the default workspace', async () => {
    vi.mocked(api.fetchDashboardOverview).mockResolvedValue(mockOverviewData);
    const view = renderDashboard();
    fireEvent.click(screen.getByRole('button', { name: 'Tùy biến' }));
    fireEvent.click(screen.getByRole('checkbox', { name: 'Chỉ số vận hành' }));
    expect(screen.queryByRole('region', { name: 'Chỉ số vận hành' })).not.toBeInTheDocument();
    expect(JSON.parse(localStorage.getItem('dashboard.panels.v1')!).signals).toBe(false);
    view.unmount();
    renderDashboard();
    expect(screen.queryByRole('region', { name: 'Chỉ số vận hành' })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Tùy biến' }));
    fireEvent.click(screen.getByRole('button', { name: 'Khôi phục mặc định' }));
    expect(screen.getByRole('region', { name: 'Chỉ số vận hành' })).toBeInTheDocument();
  });

  it('ignores malformed saved preferences', () => {
    localStorage.setItem('dashboard.panels.v1', '{broken');
    vi.mocked(api.fetchDashboardOverview).mockResolvedValue(mockOverviewData);
    renderDashboard();
    expect(screen.getByRole('region', { name: 'Chỉ số vận hành' })).toBeInTheDocument();
  });

  it('opens a metric chart on demand for the selected time window and returns focus on close', async () => {
    vi.mocked(api.fetchDashboardOverview).mockResolvedValue(mockOverviewData);
    vi.mocked(api.fetchTelemetryQueryRange).mockResolvedValue({ status: 'success', query: '', start: 100, end: 110, step: '10s', result: [{ metric: {}, values: [[100, '14.5'], [110, '18']] }] });
    renderDashboard();
    await screen.findByText('14,5');
    expect(api.fetchTelemetryQueryRange).not.toHaveBeenCalled();
    fireEvent.change(screen.getByRole('combobox', { name: 'Khoảng thời gian' }), { target: { value: '60' } });
    const trigger = screen.getByRole('button', { name: 'Xem biểu đồ Lưu lượng' });
    trigger.focus();
    fireEvent.click(trigger);
    const drawer = screen.getByRole('complementary', { name: 'Chi tiết Lưu lượng' });
    await waitFor(() => expect(drawer.querySelector('svg.metric-svg')).toBeInTheDocument());
    const request = vi.mocked(api.fetchTelemetryQueryRange).mock.calls[0][0];
    expect(request.end - request.start).toBe(3600);
    expect(request.query).toBe('sum(rate(http_requests_total[1m]))');
    fireEvent.keyDown(within(drawer).getByRole('button', { name: 'Đóng chi tiết' }), { key: 'Escape' });
    expect(screen.queryByRole('complementary')).not.toBeInTheDocument();
    expect(trigger).toHaveFocus();
  });

  it('shows target detail and opens logs from the observation diagram', async () => {
    const scrollIntoView = vi.fn();
    Object.defineProperty(HTMLElement.prototype, 'scrollIntoView', { configurable: true, value: scrollIntoView });
    vi.mocked(api.fetchDashboardOverview).mockResolvedValue(mockOverviewData);
    renderDashboard();
    await screen.findByText('1/1 đích UP');
    fireEvent.click(screen.getByRole('button', { name: /chi tiết nguồn/i }));
    const drawer = screen.getByRole('complementary', { name: 'Chi tiết Nguồn dữ liệu' });
    expect(within(drawer).getByText('sample-service:8001')).toBeInTheDocument();
    expect(within(drawer).getByRole('link', { name: /mở sơ đồ dịch vụ/i })).toHaveAttribute('href', '/cloud-topology');
    fireEvent.click(within(drawer).getByRole('button', { name: 'Đóng chi tiết' }));
    fireEvent.click(screen.getByRole('button', { name: /nhật ký tập trung/i }));
    expect(screen.getByRole('region', { name: 'Nhật ký hệ thống' })).toBeInTheDocument();
    expect(scrollIntoView).toHaveBeenCalledWith({ block: 'start' });
  });

  it('shows unavailable metric history with a working retry', async () => {
    vi.mocked(api.fetchDashboardOverview).mockResolvedValue(mockOverviewData);
    vi.mocked(api.fetchTelemetryQueryRange).mockRejectedValueOnce(new Error('metrics unavailable'));
    renderDashboard();
    await screen.findByText('14,5');
    fireEvent.click(screen.getByRole('button', { name: 'Xem biểu đồ Lưu lượng' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Không tải được biểu đồ');
    vi.mocked(api.fetchTelemetryQueryRange).mockResolvedValue({ status: 'success', query: '', start: 100, end: 110, step: '10s', result: [] });
    fireEvent.click(screen.getByRole('button', { name: 'Thử lại biểu đồ' }));
    expect(await screen.findByText('Chưa có mẫu trong khoảng thời gian này')).toBeInTheDocument();
  });

  it('does not keep a cached metric snapshot looking current after refresh failure', async () => {
    vi.mocked(api.fetchDashboardOverview).mockResolvedValue(mockOverviewData);
    renderDashboard();
    await screen.findByText('14,5');
    vi.mocked(api.fetchDashboardOverview).mockRejectedValue(new Error('offline'));
    fireEvent.click(screen.getByRole('button', { name: 'Làm mới tổng quan' }));
    await waitFor(() => expect(screen.queryByText('14,5')).not.toBeInTheDocument());
    expect(within(screen.getByRole('region', { name: 'Chỉ số vận hành' })).getAllByText('Chưa có dữ liệu')).toHaveLength(4);
  });
});

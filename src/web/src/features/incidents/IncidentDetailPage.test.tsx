import { fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, describe, it, expect, vi } from 'vitest';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { IncidentDetailPage } from './IncidentDetailPage';
import type { IncidentDetailResponse } from './types';

const { fetchIncident } = vi.hoisted(() => ({
  fetchIncident: vi.fn(),
}));

const { fetchAlertDetail, reanalyzeAlert } = vi.hoisted(() => ({
  fetchAlertDetail: vi.fn(),
  reanalyzeAlert: vi.fn(),
}));

vi.mock('../../api/client', () => ({
  fetchAlertDetail,
  reanalyzeAlert,
}));

vi.mock('../dashboard/api', () => ({
  fetchTelemetryQueryRange: vi.fn().mockResolvedValue({ result: [] }),
}));

vi.mock('@xyflow/react', async () => {
  const actual = await vi.importActual<any>('@xyflow/react');
  return {
    ...actual,
    ReactFlow: ({ children }: any) => <div data-testid="embedded-investigation-flow">{children}</div>,
    Background: () => null,
    Panel: ({ children }: any) => <div>{children}</div>,
  };
});

vi.mock('../assistant/sessionApi', () => ({
  fetchSessionEvents: vi.fn().mockResolvedValue([]),
  streamSession: vi.fn().mockResolvedValue(undefined),
}));

vi.mock('./api', async () => {
  const actual = await vi.importActual<typeof import('./api')>('./api');
  return {
    ...actual,
    fetchIncident,
  };
});

const mockDetailWithAlerts: IncidentDetailResponse = {
  id: 'inc-100',
  title: 'Sự cố kết nối cơ sở dữ liệu và suy giảm hiệu năng frontend',
  status: 'OPEN',
  current_severity: 'critical',
  primary_subject: {
    kind: 'application',
    id: 'hotel-reservation',
    display_name: 'Hotel Reservation',
  },
  correlation_rule_label: 'Gom nhóm theo phiên bản lab',
  correlation_key: 'lab:run-123',
  opened_at: '2026-09-23T10:00:00Z',
  last_operational_activity_at: '2026-09-23T10:15:00Z',
  activity_time_estimated: true,
  session_id: 'session-abc-123',
  recovery_close_after: null,
  alerts: [
    {
      id: 'alert-a',
      fingerprint: 'fp-a',
      alert_name: 'Alert A - Database Connection Pool Exhausted',
      service: 'db-service',
      environment: 'production',
      severity: 'critical',
      status: 'FIRING',
      starts_at: '2026-09-23T10:00:00Z',
      resolved_at: null,
      latest_rca_state: 'COMPLETED',
      latest_rca_id: 'rca-1',
    },
    {
      id: 'alert-b',
      fingerprint: 'fp-b',
      alert_name: 'Alert B - Frontend Latency Spikes',
      service: 'frontend-service',
      environment: 'production',
      severity: 'warning',
      status: 'RESOLVED',
      starts_at: '2026-09-23T10:02:00Z',
      resolved_at: '2026-09-23T10:12:00Z',
      latest_rca_state: 'ANALYZING',
      latest_rca_id: 'rca-2',
    },
  ],
};

function renderDetail(incidentId = 'inc-100') {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });

  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[`/incidents/${incidentId}`]}>
        <Routes>
          <Route path="/incidents/:id" element={<IncidentDetailPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('IncidentDetailPage', () => {
  beforeEach(() => {
    fetchIncident.mockReset();
    fetchIncident.mockResolvedValue(mockDetailWithAlerts);
    fetchAlertDetail.mockReset();
    fetchAlertDetail.mockResolvedValue({
      id: 'alert-a',
      fingerprint: 'fp-a',
      alert_name: 'Alert A - Database Connection Pool Exhausted',
      service: 'db-service',
      environment: 'production',
      severity: 'critical',
      status: 'FIRING',
      starts_at: '2026-09-23T10:00:00Z',
      ends_at: null,
      received_at: '2026-09-23T10:00:01Z',
      version: 1,
      labels: { namespace: 'test-hotel-reservation' },
      annotations: {},
      notifications: [],
      incident: {
        id: 'inc-100',
        status: 'OPEN',
        session_id: 'session-abc-123',
        recovery_close_after: null,
      },
    });
  });

  it('renders grouped alerts and per-alert RCA states with honest impact and no fabricated aggregate RCA', async () => {
    renderDetail();

    expect(await screen.findByRole('heading', { level: 1, name: /Sự cố kết nối cơ sở dữ liệu/i })).toBeInTheDocument();

    // Grouped alerts links
    const linkA = screen.getByRole('link', { name: /^Alert A/i });
    expect(linkA).toHaveAttribute('href', '/alerts/alert-a');

    const linkB = screen.getByRole('link', { name: /^Alert B/i });
    expect(linkB).toHaveAttribute('href', '/alerts/alert-b');

    // Honest wider impact statement
    expect(screen.getByText('chưa xác định phạm vi ảnh hưởng')).toBeInTheDocument();

    // No fabricated aggregate RCA
    expect(screen.queryByText('RCA của incident')).not.toBeInTheDocument();

    // Correlation rule label
    expect(screen.getByText('Gom nhóm theo phiên bản lab')).toBeInTheDocument();

    // Per-alert RCA states displayed individually
    expect(screen.getByText('Đã hoàn thành')).toBeInTheDocument();
    expect(screen.getByText('Đang phân tích')).toBeInTheDocument();

    // Estimated activity marker
    expect(screen.getByText('Thời điểm gần nhất (ước tính)')).toBeInTheDocument();

    // Incident chat lives in the alert workspace next to the investigation graph
    const workspaceLink = screen.getByRole('link', { name: /mở workspace điều tra/i });
    expect(workspaceLink).toHaveAttribute('href', '/alerts/alert-a');
  });

  it('renders missing subject honestly when primary_subject is unknown', async () => {
    fetchIncident.mockResolvedValue({
      ...mockDetailWithAlerts,
      primary_subject: {
        kind: 'unknown',
        id: null,
        display_name: 'chưa xác định đối tượng',
      },
    });

    renderDetail();

    expect(await screen.findByText('chưa xác định đối tượng')).toBeInTheDocument();
  });

  it('does not render assistant link when session_id is null', async () => {
    fetchIncident.mockResolvedValue({
      ...mockDetailWithAlerts,
      session_id: null,
    });

    renderDetail();

    await screen.findByRole('heading', { level: 1 });
    expect(screen.queryByRole('link', { name: /mở phiên trợ lý ai/i })).not.toBeInTheDocument();
  });

  it('renders RECOVERY_PENDING status and recovery guidance honestly', async () => {
    fetchIncident.mockResolvedValue({
      ...mockDetailWithAlerts,
      status: 'RECOVERY_PENDING',
      current_severity: 'unknown',
      recovery_close_after: '2026-09-23T11:00:00Z',
    });

    renderDetail();

    expect(await screen.findByText('Chờ khôi phục')).toBeInTheDocument();
    expect(screen.getByText('Chưa rõ mức độ')).toBeInTheDocument();
    expect(screen.getByText(/giai đoạn theo dõi ổn định/i)).toBeInTheDocument();
  });

  it('shows loading state while fetching incident details', () => {
    fetchIncident.mockImplementation(() => new Promise(() => {}));
    renderDetail();

    expect(screen.getByRole('status')).toHaveAttribute('data-state', 'loading');
  });

  it('shows error state with retry on fetch failure', async () => {
    fetchIncident.mockRejectedValueOnce(new Error('Sự cố không tồn tại hoặc đã bị xóa'));
    renderDetail('inc-404');

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveAttribute('data-state', 'error');
    expect(screen.getByText('Sự cố không tồn tại hoặc đã bị xóa')).toBeInTheDocument();

    fetchIncident.mockResolvedValue(mockDetailWithAlerts);
    const retryBtn = screen.getByRole('button', { name: /thử lại/i });
    retryBtn.focus();
    expect(retryBtn).toHaveFocus();
    fireEvent.click(retryBtn);

    expect(await screen.findByRole('heading', { level: 1 })).toBeInTheDocument();
  });

  it('embeds the 3-branch InvestigationCanvas directly on the incident page and switches alerts via switcher pills', async () => {
    renderDetail();

    expect(await screen.findByRole('region', { name: 'Sơ đồ điều tra' })).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: /Telemetry K8s/i })).toBeInTheDocument();

    const pillB = screen.getByRole('button', { name: /Alert B - Frontend Latency Spikes/i });
    fireEvent.click(pillB);
    expect(pillB).toHaveAttribute('aria-pressed', 'true');
  });
});

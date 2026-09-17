import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { AlertDetail, RcaRun, TraceEvent } from '../../api/types';
import { AlertDetailPage } from './AlertDetailPage';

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

vi.mock('../assistant/sessionApi', () => ({
  fetchSessionEvents: vi.fn().mockResolvedValue([]),
  streamSession: vi.fn().mockResolvedValue(undefined),
}));

const FOLLOWS = Node.DOCUMENT_POSITION_FOLLOWING;

const baseAlert: AlertDetail = {
  id: 'alert-1',
  fingerprint: 'fp-1',
  alert_name: 'AIOpsLabHighCpu',
  service: 'adservice',
  environment: 'production',
  severity: 'warning',
  status: 'FIRING',
  starts_at: '2026-09-04T06:37:21Z',
  ends_at: null,
  received_at: '2026-09-04T06:37:21Z',
  version: 1,
  labels: {
    alertname: 'AIOpsLabHighCpu',
    service: 'adservice',
    benchmark_suite: 'aiopslab',
    benchmark_run_id: 'run-internal-id',
  },
  annotations: {
    summary: 'Ad service CPU usage and gRPC response latency rise sharply.',
    runbook_hint: 'inspect_benchmark_high_cpu',
  },
  notifications: [],
  incident: {
    id: 'inc-1',
    status: 'OPEN',
    session_id: 'session-1',
    recovery_close_after: null,
  },
};

const traceEvents: TraceEvent[] = [
  {
    id: 'evt-1',
    sequence: 1,
    phase: 'collect',
    kind: 'tool_action',
    status: 'completed',
    tool: 'query_loki_logs',
    evidence_ids: ['ev-log-1'],
  },
];

const completedRca: RcaRun = {
  id: 'run-1',
  analysis_version: 1,
  state: 'COMPLETED',
  model: 'test/model',
  started_at: '2026-09-04T04:00:00Z',
  completed_at: '2026-09-04T04:01:00Z',
  report: {
    id: 'report-1',
    summary: 'Database connectivity failed.',
    root_causes: [
      {
        rank: 1,
        title: 'Connection pool exhaustion',
        explanation: 'Pool wait time exceeded the SLO.',
        confidence: 0.9,
        evidence_ids: ['ev-log-1'],
      },
    ],
    suggested_actions: [
      {
        priority: 1,
        action: 'Restart the connection pool',
        reason: 'Clear stuck clients after confirming lock contention.',
        risk: 'LOW',
      },
    ],
    missing_data: ['jaeger'],
    overall_confidence: 0.91,
    agent_thoughts: [],
    tool_calls: [],
    trace_events: traceEvents,
    created_at: '2026-09-04T04:01:00Z',
  },
  evidences: [
    {
      id: 'ev-log-1',
      type: 'LOG',
      query_template_id: 'error_logs',
      checksum: 'log-checksum',
      redacted_excerpt: 'ERROR database connection timeout',
      freshness: '2026-09-04T04:00:30Z',
    },
  ],
};

function renderDetail() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });

  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={['/alerts/alert-1']}>
        <Routes>
          <Route path="/alerts/:id" element={<AlertDetailPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('AlertDetailPage incident profile', () => {
  beforeEach(() => {
    fetchAlertDetail.mockReset();
    reanalyzeAlert.mockReset();
    fetchAlertDetail.mockResolvedValue(baseAlert);
  });

  it('shows actionable incident context without dumping raw labels or internal version', async () => {
    renderDetail();

    expect(await screen.findByRole('heading', { name: 'AIOpsLabHighCpu' })).toBeInTheDocument();
    expect(screen.getByText('Mô phỏng · AIOpsLAB')).toBeInTheDocument();
    expect(screen.getByText('Tóm tắt cảnh báo')).toBeInTheDocument();
    expect(screen.getByText('Ad service CPU usage and gRPC response latency rise sharply.')).toBeInTheDocument();
    expect(screen.getByText('Runbook gợi ý')).toBeInTheDocument();
    expect(screen.getByText('inspect_benchmark_high_cpu')).toBeInTheDocument();
    expect(screen.getByText('Bắt đầu')).toBeInTheDocument();
    expect(screen.getByText('Tiếp nhận')).toBeInTheDocument();

    expect(screen.queryByText('Prometheus labels')).not.toBeInTheDocument();
    expect(screen.queryByText(/benchmark_suite=/)).not.toBeInTheDocument();
    expect(screen.queryByText('Phiên bản')).not.toBeInTheDocument();
    expect(screen.queryByText('Annotations')).not.toBeInTheDocument();
  });

  it('links the breadcrumb back to the incident list', async () => {
    renderDetail();

    await screen.findByRole('heading', { name: 'AIOpsLabHighCpu' });
    const breadcrumb = screen.getByRole('navigation', { name: 'Đường dẫn' });
    expect(within(breadcrumb).getByRole('link', { name: 'Sự cố' })).toHaveAttribute('href', '/');
  });

  it('reads breadcrumb, context, Agent activity, conclusions, then actions', async () => {
    fetchAlertDetail.mockResolvedValue({
      ...baseAlert,
      latest_rca: completedRca,
    });
    renderDetail();

    await screen.findByRole('heading', { name: 'AIOpsLabHighCpu' });

    const breadcrumb = screen.getByRole('navigation', { name: 'Đường dẫn' });
    const context = screen.getByRole('region', { name: 'Bối cảnh sự cố' });
    const activity = screen.getByRole('region', { name: 'Hoạt động Agent' });
    const conclusions = screen.getByRole('region', { name: 'Kết luận' });
    const actions = screen.getByRole('region', { name: 'Hành động đề xuất' });

    expect(breadcrumb.compareDocumentPosition(context) & FOLLOWS).toBeTruthy();
    expect(context.compareDocumentPosition(activity) & FOLLOWS).toBeTruthy();
    expect(activity.compareDocumentPosition(conclusions) & FOLLOWS).toBeTruthy();
    expect(conclusions.compareDocumentPosition(actions) & FOLLOWS).toBeTruthy();

    expect(within(context).getAllByText('adservice').length).toBeGreaterThan(0);
    expect(within(context).getByText(/jaeger/i)).toBeInTheDocument();
    expect(within(activity).getByTestId('trace-event')).toBeInTheDocument();
    expect(within(conclusions).getByText('Connection pool exhaustion')).toBeInTheDocument();
    expect(within(actions).getByText('Restart the connection pool')).toBeInTheDocument();
  });

  it('shows a loading state panel while the incident is fetching', () => {
    fetchAlertDetail.mockImplementation(() => new Promise(() => {}));
    renderDetail();

    expect(screen.getByRole('status')).toHaveAttribute('data-state', 'loading');
  });

  it('shows a fetch error with retry', async () => {
    fetchAlertDetail.mockRejectedValueOnce(new Error('not found'));
    renderDetail();

    const error = await screen.findByRole('alert');
    expect(error).toHaveAttribute('data-state', 'error');

    fetchAlertDetail.mockResolvedValue(baseAlert);
    const retry = screen.getByRole('button', { name: /thử lại/i });
    retry.focus();
    expect(retry).toHaveFocus();
    fireEvent.click(retry);
    expect(await screen.findByRole('heading', { name: 'AIOpsLabHighCpu' })).toBeInTheDocument();
  });
});

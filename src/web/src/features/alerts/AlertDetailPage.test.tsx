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

vi.mock('@xyflow/react', async () => {
  const actual = await vi.importActual<any>('@xyflow/react');
  return {
    ...actual,
    ReactFlow: ({ nodes, onNodeClick, children }: any) => (
      <div>
        {nodes
          .filter((node: any) => node.selectable !== false)
          .map((node: any) => (
            <button key={node.id} type="button" data-testid={`node-${node.id}`} onClick={() => onNodeClick({}, node)}>
              {node.id}
            </button>
          ))}
        {children}
      </div>
    ),
    Background: () => null,
    Panel: ({ children }: any) => <div>{children}</div>,
  };
});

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
    fireEvent.click(screen.getByRole('tab', { name: /Bối cảnh/ }));
    const context = screen.getByRole('region', { name: 'Bối cảnh sự cố' });

    expect(screen.getByText('Mô phỏng · AIOpsLAB')).toBeInTheDocument();
    expect(within(context).getByText('Tóm tắt cảnh báo')).toBeInTheDocument();
    expect(within(context).getByText('Ad service CPU usage and gRPC response latency rise sharply.')).toBeInTheDocument();
    expect(within(context).getByText('Runbook gợi ý')).toBeInTheDocument();
    expect(within(context).getByText('inspect_benchmark_high_cpu')).toBeInTheDocument();
    expect(within(context).getByText('Bắt đầu')).toBeInTheDocument();
    expect(within(context).getByText('Tiếp nhận')).toBeInTheDocument();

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

  it('opens on the incident chat and keeps the RCA report and context one tab away', async () => {
    fetchAlertDetail.mockResolvedValue({
      ...baseAlert,
      latest_rca: completedRca,
    });
    renderDetail();

    await screen.findByRole('heading', { name: 'AIOpsLabHighCpu' });
    expect(screen.getByText('Có kết luận')).toBeInTheDocument();
    expect(screen.getByText('Hoàn tất sau 60 giây')).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: /Trao đổi/ })).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByRole('region', { name: 'Thảo luận sự cố' })).toBeVisible();
    expect(screen.getByRole('region', { name: 'Sơ đồ điều tra' })).toBeInTheDocument();

    // Expanding stays on the page and keeps the chat mounted.
    const chat = screen.getByRole('region', { name: 'Thảo luận sự cố' });
    fireEvent.click(screen.getByRole('button', { name: /Mở rộng khung/ }));
    expect(chat.closest('.inv-split')).toHaveAttribute('data-left-only', 'true');
    expect(screen.getByRole('region', { name: 'Thảo luận sự cố' })).toBe(chat);
    fireEvent.click(screen.getByRole('button', { name: /Thu gọn/ }));
    expect(chat.closest('.inv-split')).not.toHaveAttribute('data-left-only');

    fireEvent.click(screen.getByRole('tab', { name: /Báo cáo RCA/ }));
    const activity = screen.getByRole('region', { name: 'Hoạt động Agent' });
    const conclusions = screen.getByRole('region', { name: 'Kết luận' });
    const actions = screen.getByRole('region', { name: 'Hành động đề xuất' });
    expect(activity.compareDocumentPosition(conclusions) & FOLLOWS).toBeTruthy();
    expect(conclusions.compareDocumentPosition(actions) & FOLLOWS).toBeTruthy();
    expect(within(activity).getByTestId('trace-event')).toBeInTheDocument();
    expect(within(conclusions).getByText('Connection pool exhaustion')).toBeInTheDocument();
    expect(within(actions).getByText('Restart the connection pool')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('tab', { name: /Bối cảnh/ }));
    const context = screen.getByRole('region', { name: 'Bối cảnh sự cố' });
    expect(within(context).getAllByText('adservice').length).toBeGreaterThan(0);
    expect(within(context).getByText(/jaeger/i)).toBeInTheDocument();
  });

  it('sends a hypothesis question from the canvas drawer into the incident chat', async () => {
    fetchAlertDetail.mockResolvedValue({
      ...baseAlert,
      latest_rca: completedRca,
    });
    renderDetail();

    await screen.findByRole('heading', { name: 'AIOpsLabHighCpu' });
    fireEvent.click(screen.getByRole('tab', { name: /Báo cáo RCA/ }));
    fireEvent.click(screen.getByTestId('node-hyp:hyp-rc-1'));
    const drawer = screen.getByRole('dialog', { name: /Giả thuyết/ });
    fireEvent.click(within(drawer).getByRole('button', { name: 'Hỏi Agent về giả thuyết này' }));

    expect(screen.getByRole('tab', { name: /Trao đổi/ })).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByRole('textbox', { name: 'Tin nhắn / Yêu cầu điều tra' })).toHaveValue(
      'Vì sao giả thuyết "Connection pool exhaustion" được xác nhận? Chứng cứ nào quan trọng nhất?',
    );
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

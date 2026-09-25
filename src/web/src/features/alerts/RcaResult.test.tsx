import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { describe, expect, it, vi } from 'vitest';
import { RcaRun, TraceEvent } from '../../api/types';
import { RcaResult } from './RcaResult';
import * as alertsApi from './rcaTraceApi';

vi.mock('./rcaTraceApi', () => ({ fetchRcaTrace: vi.fn().mockResolvedValue([]) }));

// `wrapper` (not inline JSX) so the existing `rerender` calls keep the provider.
function renderWithClient(ui: React.ReactElement) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(ui, {
    wrapper: ({ children }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>,
  });
}

const buildRcaRun = (): RcaRun => ({
  id: 'run-1',
  analysis_version: 1,
  state: 'COMPLETED',
  model: 'test/model',
  started_at: '2026-09-04T04:00:00Z',
  completed_at: '2026-09-04T04:01:00Z',
  report: {
    id: 'report-1',
    summary: 'Database connectivity failed.',
    root_causes: [],
    suggested_actions: [],
    missing_data: [],
    overall_confidence: 0.91,
    agent_thoughts: [],
    tool_calls: [],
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
      parameters: {
        profile_log_type: 'application_json',
        query: '{service="hotel-geo-service"} |~ "error"',
      },
      time_range: {
        start: '2026-09-04T03:55:00Z',
        end: '2026-09-04T04:00:00Z',
      },
      parsed: [
        {
          timestamp: '2026-09-04T03:59:51Z',
          severity: 'ERROR',
          service: 'hotel-geo-service',
          environment: 'production',
          event_type: 'database_error',
          message: 'Database connection timeout',
          attributes: { error_type: 'DBConnectionPoolTimeout' },
        },
        {
          timestamp: '2026-09-04T03:59:40Z',
          severity: 'INFO',
          service: 'hotel-geo-service',
          environment: 'production',
          event_type: 'request',
          message: 'Request accepted',
          attributes: { route: '/hotels/search' },
        },
      ],
      metadata: { parser: 'json' },
    },
    {
      id: 'ev-metric-1',
      type: 'METRIC',
      query_template_id: 'error_ratio',
      checksum: 'metric-checksum',
      redacted_excerpt: 'Metric-only content must not appear in the log table',
      freshness: '2026-09-04T04:00:30Z',
    },
  ],
} as RcaRun);

describe('RcaResult incident logs', () => {
  it('renders parsed LOG evidence as an incident-scoped log snapshot', () => {
    renderWithClient(<RcaResult rcaRun={buildRcaRun()} />);

    expect(screen.getByRole('heading', { name: 'Incident logs' })).toBeInTheDocument();
    expect(screen.getByText('Snapshot used by this RCA run')).toBeInTheDocument();
    expect(screen.getByText('error_logs')).toBeInTheDocument();
    expect(screen.getByText('application_json')).toBeInTheDocument();
    expect(screen.getByText('Database connection timeout')).toBeInTheDocument();
    expect(screen.getByText('Request accepted')).toBeInTheDocument();
    expect(screen.queryByText(/Metric-only content/)).not.toBeInTheDocument();
  });

  it('filters incident logs by message text and severity', () => {
    renderWithClient(<RcaResult rcaRun={buildRcaRun()} />);

    const search = screen.getByRole('searchbox', { name: 'Search incident logs' });
    fireEvent.change(search, { target: { value: 'database' } });
    expect(screen.getByText('Database connection timeout')).toBeInTheDocument();
    expect(screen.queryByText('Request accepted')).not.toBeInTheDocument();

    fireEvent.change(search, { target: { value: '' } });
    fireEvent.change(screen.getByRole('combobox', { name: 'Filter log severity' }), {
      target: { value: 'ERROR' },
    });
    expect(screen.getByText('Database connection timeout')).toBeInTheDocument();
    expect(screen.queryByText('Request accepted')).not.toBeInTheDocument();
  });

  it('opens structured attributes for an individual log entry', () => {
    renderWithClient(<RcaResult rcaRun={buildRcaRun()} />);

    fireEvent.click(screen.getByRole('button', {
      name: 'View log details: Database connection timeout',
    }));

    expect(screen.getByRole('heading', { name: 'Log details' })).toBeInTheDocument();
    expect(screen.getByText(/DBConnectionPoolTimeout/)).toBeInTheDocument();
    expect(screen.getByText('production')).toBeInTheDocument();
  });

  it('shows the redacted evidence excerpt when parsed logs are unavailable', () => {
    const run = buildRcaRun();
    run.evidences = [
      {
        id: 'ev-log-legacy',
        type: 'LOG',
        query_template_id: 'legacy_error_logs',
        checksum: 'legacy-checksum',
        redacted_excerpt: 'ERROR legacy raw timeout log',
        freshness: '2026-09-04T04:00:30Z',
      },
    ];

    renderWithClient(<RcaResult rcaRun={run} />);

    expect(screen.getByText('Raw redacted snapshot')).toBeInTheDocument();
    expect(screen.getByText('ERROR legacy raw timeout log')).toBeInTheDocument();
  });
});

describe('RcaResult agent trace', () => {
  it('prefers non-empty trace_events over legacy thoughts and tools', () => {
    const run = buildRcaRun();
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
      {
        id: 'evt-2',
        sequence: 2,
        phase: 'action',
        kind: 'suggested_action',
        status: 'awaiting_approval',
        evidence_ids: [],
      },
    ];
    run.report!.trace_events = traceEvents;
    run.report!.agent_thoughts = ['Legacy thought that must not appear'];
    run.report!.tool_calls = [
      { tool: 'legacy_tool', status: 'success', summary: 'legacy summary' },
    ];

    renderWithClient(<RcaResult rcaRun={run} />);

    expect(screen.getAllByTestId('trace-event').map((node) => node.dataset.sequence)).toEqual([
      '1',
      '2',
    ]);
    expect(screen.getByText('Đang chờ phê duyệt')).toBeInTheDocument();
    expect(screen.queryByText('Không có thứ tự chính xác cho bản phân tích này')).not.toBeInTheDocument();
    expect(screen.queryByText('Legacy thought that must not appear')).not.toBeInTheDocument();
    expect(screen.queryByText(/legacy_tool/)).not.toBeInTheDocument();
  });

  it('uses the labeled legacy fallback when trace_events are empty', () => {
    const run = buildRcaRun();
    run.report!.trace_events = [];
    run.report!.agent_thoughts = [
      'Thought one about alert intake',
      'Thought two about metrics plan',
    ];
    run.report!.tool_calls = [
      { tool: 'query_prometheus_metric', status: 'success', summary: 'metrics collected' },
    ];

    renderWithClient(<RcaResult rcaRun={run} />);

    expect(screen.getByText('Không có thứ tự chính xác cho bản phân tích này')).toBeInTheDocument();
    expect(screen.queryByTestId('trace-event')).not.toBeInTheDocument();

    const firstThought = screen.getByText('Thought one about alert intake');
    const secondThought = screen.getByText('Thought two about metrics plan');
    const firstTool = screen.getByText(/query_prometheus_metric/);
    expect(firstThought.compareDocumentPosition(secondThought) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(secondThought.compareDocumentPosition(firstTool) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });
});

describe('RcaResult operational states', () => {
  it('shows an empty state when no RCA run exists', () => {
    renderWithClient(<RcaResult />);

    const panel = screen.getByRole('status');
    expect(panel).toHaveAttribute('data-state', 'empty');
    expect(panel).toHaveTextContent('Chưa có phân tích RCA');
  });

  it('shows queued, collecting, and analyzing as loading states', () => {
    const queued = buildRcaRun();
    queued.state = 'QUEUED';
    queued.report = undefined;
    const { rerender } = renderWithClient(<RcaResult rcaRun={queued} />);
    expect(screen.getByRole('status')).toHaveAttribute('data-state', 'loading');
    expect(screen.getByText(/chờ worker/i)).toBeInTheDocument();

    const collecting = { ...queued, state: 'COLLECTING_CONTEXT' as const };
    rerender(<RcaResult rcaRun={collecting} />);
    expect(screen.getByRole('status')).toHaveAttribute('data-state', 'loading');
    expect(screen.getByText(/PromQL/i)).toBeInTheDocument();

    const analyzing = { ...queued, state: 'ANALYZING' as const };
    rerender(<RcaResult rcaRun={analyzing} />);
    expect(screen.getByRole('status')).toHaveAttribute('data-state', 'loading');
    expect(screen.getByText(/LLM đang tổng hợp/i)).toBeInTheDocument();
  });

  it('shows a failed analysis with retry', () => {
    const run = buildRcaRun();
    run.state = 'FAILED';
    run.error_code = 'LLM_TIMEOUT';
    run.report = undefined;
    const onReanalyze = vi.fn();

    renderWithClient(<RcaResult rcaRun={run} onReanalyze={onReanalyze} />);

    const panel = screen.getByRole('alert');
    expect(panel).toHaveAttribute('data-state', 'error');
    expect(panel).toHaveTextContent('LLM_TIMEOUT');
    fireEvent.click(screen.getByRole('button', { name: /thử lại/i }));
    expect(onReanalyze).toHaveBeenCalledTimes(1);
  });

  it('shows insufficient evidence with missing sources', () => {
    const run = buildRcaRun();
    run.state = 'INSUFFICIENT_DATA';
    run.report!.root_causes = [];
    run.report!.suggested_actions = [];
    run.report!.missing_data = ['prometheus', 'loki'];

    renderWithClient(<RcaResult rcaRun={run} />);

    const panel = screen.getByRole('status');
    expect(panel).toHaveAttribute('data-state', 'insufficient');
    expect(panel).toHaveTextContent(/prometheus/i);
    expect(panel).toHaveTextContent(/loki/i);
  });

  it('renders completed conclusions and suggested actions in workspace regions', () => {
    const run = buildRcaRun();
    run.report!.root_causes = [
      {
        rank: 1,
        title: 'Connection pool exhaustion',
        explanation: 'Pool wait time exceeded the SLO.',
        confidence: 0.9,
        evidence_ids: ['ev-log-1'],
      },
    ];
    run.report!.suggested_actions = [
      {
        priority: 1,
        action: 'Restart the connection pool',
        reason: 'Clear stuck clients.',
        risk: 'LOW',
      },
    ];
    run.report!.trace_events = [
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

    renderWithClient(<RcaResult rcaRun={run} />);

    expect(screen.getByText('Database connectivity failed.')).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Hoạt động Agent' })).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Kết luận' })).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Hành động đề xuất' })).toBeInTheDocument();
    expect(screen.getByText('Connection pool exhaustion')).toBeInTheDocument();
    expect(screen.getByText('Restart the connection pool')).toBeInTheDocument();
    expect(screen.getByText('Rủi ro thấp')).toBeInTheDocument();
    expect(screen.queryByText(/LOW risk/i)).not.toBeInTheDocument();
  });

  it('shows agent steps live while the analysis is still running', async () => {
    vi.mocked(alertsApi.fetchRcaTrace).mockResolvedValue([
      { id: 't1', sequence: 1, phase: 'collect_context', kind: 'phase', status: 'completed', evidence_ids: [] },
      { id: 't2', sequence: 2, phase: 'query_metrics', kind: 'tool_action', status: 'running', tool: 'prometheus', evidence_ids: [] },
    ]);

    renderWithClient(
      <RcaResult
        rcaRun={{ id: 'run-1', analysis_version: 1, state: 'ANALYZING', started_at: '2026-09-28T04:00:00Z' }}
        onReanalyze={vi.fn()}
        isReanalyzing={false}
      />,
    );

    expect(await screen.findByText('collect_context')).toBeInTheDocument();
    expect(screen.getByText('query_metrics')).toBeInTheDocument();
    expect(alertsApi.fetchRcaTrace).toHaveBeenCalledWith('run-1');
  });
});

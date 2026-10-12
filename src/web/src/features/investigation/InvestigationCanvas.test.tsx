import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import type { AlertDetail, RcaRun } from '../../api/types';
import { InvestigationCanvas } from './InvestigationCanvas';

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

vi.mock('../dashboard/api', () => ({
  fetchTelemetryQueryRange: vi.fn().mockResolvedValue({ result: [] }),
}));

const alert: AlertDetail = {
  id: 'alert-1',
  fingerprint: 'fp-1',
  alert_name: 'High latency on flight-query-api',
  service: 'flight-query-api',
  environment: 'production',
  severity: 'warning',
  status: 'FIRING',
  starts_at: '2026-09-04T04:00:00Z',
  ends_at: null,
  received_at: '2026-09-04T04:00:01Z',
  version: 1,
  labels: {},
  annotations: { summary: 'p99 latency above 2s' },
  notifications: [],
  incident: null,
};

const run: RcaRun = {
  id: 'run-1',
  analysis_version: 1,
  state: 'COMPLETED',
  started_at: '2026-09-04T04:00:00Z',
  completed_at: '2026-09-04T04:02:00Z',
  report: {
    id: 'report-1',
    summary: 'CPU exhaustion on flight-db slows search.',
    root_causes: [
      {
        rank: 1,
        title: 'DB CPU exhaustion',
        explanation: 'CPU on flight-db hit 98%.',
        confidence: 0.86,
        evidence_ids: ['ev-metric-1'],
        service: 'flight-db',
        causal_chain: [
          { from_node: 'flight-db', to_node: 'flight-query-api', mechanism: 'Slow queries back up the API', evidence_ids: [] },
        ],
      },
    ],
    suggested_actions: [{ priority: 1, action: 'Scale flight-db', reason: 'Relieve CPU', risk: 'MEDIUM' }],
    missing_data: [],
    overall_confidence: 0.86,
    trace_events: [
      {
        id: 'evt-1',
        sequence: 1,
        phase: 'gala_agent',
        kind: 'tool_action',
        status: 'completed',
        tool: 'query_metrics',
        redacted_args: { service: 'flight-db' },
        rationale_summary: '[flight-db] Check CPU saturation',
        observation_summary: 'CPU stayed above 95% for 6 minutes.',
        evidence_ids: ['ev-metric-1'],
      },
    ],
    hypotheses: [
      {
        id: 'hyp-flight-db',
        parent_id: null,
        title: 'DB CPU exhaustion',
        service: 'flight-db',
        status: 'VALIDATED',
        confidence: 0.86,
        rationale: 'Traffic spike exhausted database CPU.',
        supporting_evidence_ids: ['ev-metric-1'],
        counter_evidence_ids: [],
        missing_information: [],
        root_cause_rank: 1,
      },
      {
        id: 'hyp-locks',
        parent_id: 'hyp-flight-db',
        title: 'Excessive DB locks',
        service: null,
        status: 'INVALIDATED',
        confidence: 0.05,
        rationale: 'No lock waits in traces.',
        supporting_evidence_ids: [],
        counter_evidence_ids: ['ev-log-1'],
        missing_information: [],
        root_cause_rank: null,
      },
    ],
    created_at: '2026-09-04T04:02:00Z',
  },
  evidences: [
    {
      id: 'ev-metric-1',
      type: 'METRIC',
      query_template_id: 'cpu_saturation',
      checksum: 'c1',
      redacted_excerpt: 'cpu=0.98',
      freshness: '2026-09-04T04:01:00Z',
    },
    {
      id: 'ev-log-1',
      type: 'LOG',
      query_template_id: 'db_lock_logs',
      checksum: 'c2',
      redacted_excerpt: '',
      freshness: '2026-09-04T04:01:00Z',
      parsed: [{ timestamp: '2026-09-04T04:01:00Z', severity: 'info', service: 'flight-db', message: 'checkpoint complete' }],
    },
  ],
};

function renderCanvas(onAsk = vi.fn()) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <InvestigationCanvas alert={alert} run={run} onAsk={onAsk} />
    </QueryClientProvider>,
  );
  return onAsk;
}

describe('InvestigationCanvas', () => {
  it('shows hypothesis counts in the legend', () => {
    renderCanvas();

    const legend = screen.getByLabelText('Chú giải giả thuyết');
    expect(within(legend).getByText('Đã xác nhận').parentElement).toHaveTextContent('1');
    expect(within(legend).getByText('Đã loại bỏ').parentElement).toHaveTextContent('1');
    expect(screen.queryByTestId('node-frame:context')).not.toBeInTheDocument();
  });

  it('opens a hypothesis drawer with evidence, propagation chain and research steps', () => {
    const onAsk = renderCanvas();

    fireEvent.click(screen.getByTestId('node-hyp:hyp-flight-db'));
    const drawer = screen.getByRole('dialog', { name: /Giả thuyết/ });

    expect(within(drawer).getByRole('heading', { name: 'DB CPU exhaustion' })).toBeInTheDocument();
    expect(within(drawer).getByText('Traffic spike exhausted database CPU.')).toBeInTheDocument();
    expect(within(drawer).getAllByText('cpu_saturation')).toHaveLength(2);
    expect(within(drawer).getByText('Slow queries back up the API')).toBeInTheDocument();
    expect(within(drawer).getByText('[flight-db] Check CPU saturation')).toBeInTheDocument();
    expect(within(drawer).getByText('CPU stayed above 95% for 6 minutes.')).toBeInTheDocument();

    fireEvent.click(within(drawer).getByRole('button', { name: /Excessive DB locks/ }));
    expect(within(drawer).getByRole('heading', { name: 'Excessive DB locks' })).toBeInTheDocument();
    expect(within(drawer).getByText('Chứng cứ phản bác')).toBeInTheDocument();
    expect(within(drawer).getByText('checkpoint complete')).toBeInTheDocument();

    fireEvent.click(within(drawer).getByRole('button', { name: 'Hỏi Agent về giả thuyết này' }));
    expect(onAsk).toHaveBeenCalledWith('Vì sao giả thuyết "Excessive DB locks" bị loại bỏ?');
  });

  it('shows conclusion actions and closes the drawer with Escape', () => {
    renderCanvas();

    fireEvent.click(screen.getByTestId('node-conclusion'));
    const drawer = screen.getByRole('dialog', { name: /Kết luận/ });
    expect(within(drawer).getByText('Scale flight-db')).toBeInTheDocument();
    expect(within(drawer).getByText('Rủi ro trung bình')).toBeInTheDocument();

    fireEvent.keyDown(drawer, { key: 'Escape' });
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });
});

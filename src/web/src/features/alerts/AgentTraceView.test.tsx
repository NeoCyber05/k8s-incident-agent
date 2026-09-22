import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { Evidence, ToolCall, TraceEvent } from '../../api/types';
import { AgentTraceView } from './AgentTraceView';

const evidences: Evidence[] = [
  {
    id: 'ev-log-1',
    type: 'LOG',
    query_template_id: 'error_logs',
    checksum: 'log-checksum',
    redacted_excerpt: 'ERROR database connection timeout',
    freshness: '2026-09-04T04:00:30Z',
  },
];

const orderedEvents: TraceEvent[] = [
  {
    id: 'evt-1',
    sequence: 1,
    phase: 'collect',
    kind: 'tool_action',
    status: 'completed',
    tool: 'query_loki_logs',
    redacted_args: { query: '{service="hotel-geo-service"}', token: '[REDACTED]' },
    evidence_ids: [],
  },
  {
    id: 'evt-2',
    sequence: 2,
    phase: 'collect',
    kind: 'evidence',
    status: 'completed',
    evidence_ids: ['ev-log-1'],
  },
  {
    id: 'evt-3',
    sequence: 3,
    phase: 'action',
    kind: 'suggested_action',
    status: 'awaiting_approval',
    rationale_summary: 'Restart the connection pool after confirming lock contention.',
    evidence_ids: [],
  },
];

const event = (
  overrides: Partial<TraceEvent> & Pick<TraceEvent, 'id' | 'sequence' | 'kind' | 'status'>,
): TraceEvent => ({
  phase: 'investigation',
  evidence_ids: [],
  ...overrides,
});

describe('AgentTraceView', () => {
  it('renders ordered events, selects evidence, and shows awaiting approval', () => {
    const selectEvidence = vi.fn();

    render(
      <AgentTraceView
        traceEvents={orderedEvents}
        evidences={evidences}
        onSelectEvidence={selectEvidence}
      />,
    );

    expect(screen.getAllByTestId('trace-event').map((node) => node.dataset.sequence)).toEqual([
      '1',
      '2',
      '3',
    ]);
    const evidence = screen.getByRole('button', { name: /ev-log-1/i });
    expect(evidence).toBeVisible();
    evidence.focus();
    expect(evidence).toHaveFocus();
    fireEvent.click(evidence);
    expect(selectEvidence).toHaveBeenCalledWith(evidences[0]);
    expect(screen.getByText('Đang chờ phê duyệt')).toBeInTheDocument();
  });

  it('sorts a defensive copy by sequence without mutating the input', () => {
    const unsorted: TraceEvent[] = [orderedEvents[2], orderedEvents[0], orderedEvents[1]];

    render(<AgentTraceView traceEvents={unsorted} evidences={evidences} />);

    expect(screen.getAllByTestId('trace-event').map((node) => node.dataset.sequence)).toEqual([
      '1',
      '2',
      '3',
    ]);
    expect(unsorted.map((item) => item.sequence)).toEqual([3, 1, 2]);
  });

  it('keeps failed and unavailable events in sequence', () => {
    render(
      <AgentTraceView
        traceEvents={[
          event({ id: 'ok', sequence: 1, kind: 'tool_action', status: 'completed', tool: 'query_prometheus_metric' }),
          event({
            id: 'fail',
            sequence: 2,
            kind: 'observation',
            status: 'failed',
            observation_summary: 'PromQL query failed',
          }),
          event({
            id: 'missing',
            sequence: 3,
            kind: 'observation',
            status: 'unavailable',
            observation_summary: 'Loki stream unavailable',
          }),
        ]}
      />,
    );

    expect(screen.getAllByTestId('trace-event').map((node) => node.dataset.sequence)).toEqual([
      '1',
      '2',
      '3',
    ]);
    expect(screen.getByText('Thất bại')).toBeInTheDocument();
    expect(screen.getByText('Không khả dụng')).toBeInTheDocument();
    expect(screen.getByText('PromQL query failed')).toBeInTheDocument();
    expect(screen.getByText('Loki stream unavailable')).toBeInTheDocument();
  });

  it('renders unresolved evidence IDs as disabled unavailable text', () => {
    render(
      <AgentTraceView
        traceEvents={[
          event({
            id: 'ghost',
            sequence: 1,
            kind: 'evidence',
            status: 'completed',
            evidence_ids: ['ghost-ev'],
          }),
        ]}
        evidences={evidences}
      />,
    );

    expect(screen.getByText(/Chứng cứ không khả dụng.*ghost-ev/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /ghost-ev/i })).not.toBeInTheDocument();
  });

  it('uses distinct Vietnamese labels for action states and never renders an execute button', () => {
    render(
      <AgentTraceView
        traceEvents={[
          event({ id: 'suggest', sequence: 1, kind: 'suggested_action', status: 'pending' }),
          event({ id: 'wait', sequence: 2, kind: 'approval', status: 'awaiting_approval' }),
          event({ id: 'ok', sequence: 3, kind: 'approval', status: 'approved' }),
          event({ id: 'no', sequence: 4, kind: 'approval', status: 'rejected' }),
          event({ id: 'done', sequence: 5, kind: 'execution_result', status: 'completed' }),
        ]}
      />,
    );

    expect(screen.getByText('Hành động đề xuất')).toBeInTheDocument();
    expect(screen.getByText('Đang chờ phê duyệt')).toBeInTheDocument();
    expect(screen.getByText('Đã phê duyệt')).toBeInTheDocument();
    expect(screen.getByText('Đã từ chối')).toBeInTheDocument();
    expect(screen.getByText('Kết quả thực thi')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /thực thi|execute/i })).not.toBeInTheDocument();
  });

  it('shows only server-redacted tool arguments', () => {
    render(<AgentTraceView traceEvents={orderedEvents} evidences={evidences} />);

    expect(screen.getByText(/\[REDACTED\]/)).toBeInTheDocument();
    expect(screen.getByText(/hotel-geo-service/)).toBeInTheDocument();
  });

  it('renders a labeled legacy fallback and does not insert tools between thoughts', () => {
    const legacyThoughts = [
      'Thought one about alert intake',
      'Thought two about metrics plan',
    ];
    const legacyToolCalls: ToolCall[] = [
      {
        tool: 'query_prometheus_metric',
        args: { template_id: 'error_ratio' },
        status: 'success',
        summary: 'metrics collected',
      },
      {
        tool: 'query_loki_logs',
        status: 'success',
        summary: 'logs collected',
      },
    ];

    render(
      <AgentTraceView
        legacyThoughts={legacyThoughts}
        legacyToolCalls={legacyToolCalls}
      />,
    );

    expect(screen.getByText('Không có thứ tự chính xác cho bản phân tích này')).toBeInTheDocument();
    expect(screen.queryByTestId('trace-event')).not.toBeInTheDocument();

    const firstThought = screen.getByText('Thought one about alert intake');
    const secondThought = screen.getByText('Thought two about metrics plan');
    const firstTool = screen.getByText(/query_prometheus_metric/);

    expect(firstThought.compareDocumentPosition(secondThought) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(secondThought.compareDocumentPosition(firstTool) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it('prefers non-empty trace events over legacy arrays', () => {
    render(
      <AgentTraceView
        traceEvents={orderedEvents}
        legacyThoughts={['Legacy thought must not appear']}
        legacyToolCalls={[{ tool: 'legacy_tool', status: 'success', summary: 'legacy' }]}
        evidences={evidences}
      />,
    );

    expect(screen.queryByText('Không có thứ tự chính xác cho bản phân tích này')).not.toBeInTheDocument();
    expect(screen.queryByText('Legacy thought must not appear')).not.toBeInTheDocument();
    expect(screen.queryByText(/legacy_tool/)).not.toBeInTheDocument();
    expect(screen.getAllByTestId('trace-event')).toHaveLength(3);
  });
});

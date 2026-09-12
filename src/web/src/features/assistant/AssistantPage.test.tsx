import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { AssistantTimeline } from './AssistantTimeline';
import { AssistantPage } from './AssistantPage';
import { ToolCallCard } from './ToolCallCard';
import { streamAssistant } from './api';
import { reduceAssistantEvent as reduceEvent } from './reduceAssistantEvent';
import type { AssistantStreamEvent } from './types';

function actionEvent(type: AssistantStreamEvent['type'], payload: Record<string, unknown>): AssistantStreamEvent {
  return {
    run_id: 'r-1',
    sequence: 1,
    timestamp: '2026-09-10T12:00:00Z',
    type,
    payload,
  };
}

vi.mock('./api', () => ({
  streamAssistant: vi.fn().mockResolvedValue(undefined),
}));

describe('AssistantPage', () => {
  beforeEach(() => {
    vi.mocked(streamAssistant).mockResolvedValue(undefined);
  });

  it('renders a practical empty state and suggestion buttons', () => {
    render(<AssistantPage />);
    expect(screen.getByRole('heading', { name: /bắt đầu một phiên điều tra/i })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /dịch vụ có mức sử dụng cpu/i })).toBeInTheDocument();
  });

  it('uses operator-facing language instead of implementation terminology', () => {
    render(<AssistantPage />);
    expect(screen.getByRole('heading', { name: /phân tích vận hành/i })).toBeInTheDocument();
    expect(screen.queryByText(/agent runtime/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/tin nhắn cho agent/i)).not.toBeInTheDocument();
  });

  it('puts agent narration before the tool card and answer in one timeline', () => {
    render(<AssistantTimeline items={[
      { kind: 'agent', sequence: 1, content: 'Mình sẽ kiểm tra metric.' },
      { kind: 'tool', sequence: 2, id: 'call-1', name: 'query_prometheus', status: 'success' },
      { kind: 'answer', sequence: 3, content: 'Baseline đã lệch.' },
    ]} />);
    const items = screen.getAllByTestId('assistant-timeline-item');
    expect(items).toHaveLength(3);
    expect(items[0]).toHaveTextContent('Mình sẽ kiểm tra metric.');
    expect(items[1]).toHaveTextContent('Prometheus metrics');
    expect(items[2]).toHaveTextContent('Baseline đã lệch.');
  });

  it('shows a bot avatar for every assistant message', () => {
    render(<AssistantTimeline items={[
      { kind: 'agent', sequence: 1, content: 'Đang kiểm tra.' },
      { kind: 'answer', sequence: 2, content: 'Đã kiểm tra xong.' },
    ]} />);

    expect(screen.getAllByLabelText('Trợ lý AI')).toHaveLength(2);
  });

  it('labels analysis narration but leaves the final answer unlabeled', () => {
    render(<AssistantTimeline items={[
      { kind: 'agent', sequence: 1, content: 'Đang kiểm tra.' },
      { kind: 'answer', sequence: 2, content: 'Đã kiểm tra xong.' },
    ]} />);
    const items = screen.getAllByTestId('assistant-timeline-item');

    expect(items[0]).toHaveTextContent('Phân tích');
    expect(items[1]).not.toHaveTextContent('Kết luận');
  });

  it('puts a suggestion into the composer without sending it', () => {
    render(<AssistantPage />);
    fireEvent.click(screen.getByRole('button', { name: /dịch vụ có mức sử dụng cpu/i }));
    expect((screen.getByRole('textbox', { name: /yêu cầu điều tra/i }) as HTMLTextAreaElement).value).toContain('CPU');
  });

  it('shows analysis activity while the streamed turn is pending', async () => {
    let finishStream: (() => void) | undefined;
    vi.mocked(streamAssistant).mockImplementation(() => new Promise<void>((resolve) => {
      finishStream = resolve;
    }));
    render(<AssistantPage />);

    fireEvent.change(screen.getByRole('textbox', { name: /yêu cầu điều tra/i }), {
      target: { value: 'Hệ thống đang như thế nào?' },
    });
    fireEvent.click(screen.getByRole('button', { name: /gửi yêu cầu/i }));

    expect(await screen.findByRole('status')).toHaveTextContent('Đang phân tích yêu cầu');
    finishStream?.();
    await waitFor(() => expect(screen.queryByRole('status')).not.toBeInTheDocument());
  });

  it('presents the executed tool and distinguishes its query template', () => {
    render(<ToolCallCard item={{
      kind: 'tool',
      sequence: 1,
      id: 'call-1',
      name: 'query_prometheus_metric',
      status: 'running',
      arguments: { template_id: 'container_cpu_usage' },
    }} />);

    expect(screen.getByText('Công cụ sử dụng')).toBeInTheDocument();
    expect(screen.queryByText('Nguồn dữ liệu')).not.toBeInTheDocument();
    expect(screen.getByText('Prometheus metrics')).toBeInTheDocument();
    expect(screen.getByText('container_cpu_usage')).toBeInTheDocument();
    expect(screen.getByText('Đang truy vấn')).toBeInTheDocument();
  });

  it('presents simulation inspection as an operator-facing data source', () => {
    render(<ToolCallCard item={{
      kind: 'tool',
      sequence: 1,
      id: 'call-lab',
      name: 'inspect_lab_runs',
      status: 'success',
    }} />);

    expect(screen.getByText('Phiên vận hành')).toBeInTheDocument();
    expect(screen.getByText('Hoàn tất')).toBeInTheDocument();
  });

  it('does not show environment classification copy', () => {
    render(<AssistantPage />);
    expect(screen.getByText(/có kiểm soát phê duyệt/i)).toBeInTheDocument();
    expect(screen.queryByText(/production|lab|local|sandbox|mô phỏng|fixture/i)).not.toBeInTheDocument();
  });

  it('updates the same action card through approval, execution, and verification', () => {
    const proposed = reduceEvent([], actionEvent('action_proposed', { action_id: 'a-1', state: 'awaiting_approval' }));
    const approved = reduceEvent(proposed, actionEvent('approval_resolved', { action_id: 'a-1', state: 'approved' }));
    const done = reduceEvent(approved, actionEvent('verification_completed', { action_id: 'a-1', state: 'succeeded' }));
    expect(done).toHaveLength(1);
    expect(done[0]).toMatchObject({ kind: 'action', id: 'a-1', state: 'succeeded' });
  });
});

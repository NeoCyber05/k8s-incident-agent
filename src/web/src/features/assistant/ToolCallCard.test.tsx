import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { AssistantTimeline } from './AssistantTimeline';
import type { TimelineItem } from './types';

const tool = (id: string, status: 'running' | 'success' | 'error', durationMs?: number): TimelineItem => ({ kind: 'tool', sequence: Number(id), id, name: 'query_prometheus', status, durationMs });

describe('tool call grouping', () => {
  it('folds a finished run of tool calls into one summary that can be reopened', () => {
    render(<AssistantTimeline items={[tool('1', 'success', 400), tool('2', 'error', 900), { kind: 'answer', sequence: 3, content: 'Xong.' }]} />);

    const summary = screen.getByRole('button', { name: /Đã dùng 2 công cụ/ });
    expect(summary).toHaveAttribute('aria-expanded', 'false');
    expect(summary).toHaveTextContent('1 lỗi');
    expect(summary).toHaveTextContent('1.3 s');
    expect(screen.queryByText('Công cụ sử dụng')).not.toBeInTheDocument();

    fireEvent.click(summary);
    expect(screen.getAllByText('Công cụ sử dụng')).toHaveLength(2);
  });

  it('keeps a group open while a call is still running and leaves single calls ungrouped', () => {
    const { rerender } = render(<AssistantTimeline items={[tool('1', 'success', 10), tool('2', 'running')]} />);
    expect(screen.getByRole('button', { name: /Đang gọi công cụ · 1\/2 xong/ })).toHaveAttribute('aria-expanded', 'true');

    rerender(<AssistantTimeline items={[tool('1', 'success', 10)]} />);
    expect(screen.queryByRole('button', { name: /công cụ ·|Đã dùng/ })).not.toBeInTheDocument();
    expect(screen.getByText('Công cụ sử dụng')).toBeInTheDocument();
  });
});

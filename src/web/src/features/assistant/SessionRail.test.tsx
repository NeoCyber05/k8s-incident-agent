import { fireEvent, render, screen, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { SessionRail } from './SessionRail';
import type { ChatSessionSummary } from './sessionTypes';

const NOW = new Date('2026-09-28T10:00:00');

function session(overrides: Partial<ChatSessionSummary> & { id: string }): ChatSessionSummary {
  return {
    kind: 'ADHOC',
    status: 'ACTIVE',
    title: overrides.id,
    scope: { type: 'SYSTEM' },
    has_operator_activity: true,
    last_activity_at: NOW.toISOString(),
    ...overrides,
  };
}

function renderRail(sessions: ChatSessionSummary[], props: Partial<React.ComponentProps<typeof SessionRail>> = {}) {
  return render(
    <SessionRail
      sessions={sessions}
      onSelectSession={vi.fn()}
      onNewSession={vi.fn()}
      now={NOW}
      {...props}
    />,
  );
}

describe('SessionRail', () => {
  it('keeps closed incidents out of the in-progress group behind a collapsed section', () => {
    renderRail([
      session({ id: 'open-incident', kind: 'INCIDENT', status: 'ACTIVE', title: 'Frontend lỗi 5xx' }),
      session({ id: 'closed-incident', kind: 'INCIDENT', status: 'CLOSED', title: 'Search chậm' }),
    ]);

    const inProgress = screen.getByRole('region', { name: 'Đang xử lý' });
    expect(within(inProgress).getByText('Frontend lỗi 5xx')).toBeInTheDocument();
    expect(within(inProgress).queryByText('Search chậm')).not.toBeInTheDocument();
    expect(screen.queryByText('Search chậm')).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /sự cố đã đóng/i }));
    expect(screen.getByText('Search chậm')).toBeInTheDocument();
  });

  it('groups investigations by recency with dates for older sessions', () => {
    renderRail([
      session({ id: 'today', title: 'Phiên hôm nay', last_activity_at: '2026-09-28T09:15:00' }),
      session({ id: 'yesterday', title: 'Phiên hôm qua', last_activity_at: '2026-09-27T09:15:00' }),
      session({ id: 'old', title: 'Phiên cũ', last_activity_at: '2026-08-01T09:15:00' }),
    ]);

    const investigations = screen.getByRole('region', { name: 'Điều tra riêng' });
    const headings = within(investigations).getAllByRole('heading', { level: 4 }).map((h) => h.textContent);
    expect(headings).toEqual(['Hôm nay', 'Hôm qua', 'Cũ hơn']);
    expect(within(investigations).getByText('01/08')).toBeInTheDocument();
  });

  it('shows a bounded list per group and expands on demand', () => {
    const many = Array.from({ length: 12 }, (_, i) =>
      session({ id: `s-${i}`, title: `Phiên ${i}`, last_activity_at: new Date(NOW.getTime() - i * 60_000).toISOString() }),
    );
    renderRail(many);

    expect(screen.queryByText('Phiên 11')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /xem thêm 4 phiên/i }));
    expect(screen.getByText('Phiên 11')).toBeInTheDocument();
  });

  it('keeps the active session visible even beyond the preview limit', () => {
    const many = Array.from({ length: 12 }, (_, i) =>
      session({ id: `s-${i}`, title: `Phiên ${i}`, last_activity_at: new Date(NOW.getTime() - i * 60_000).toISOString() }),
    );
    renderRail(many, { activeSessionId: 's-11' });

    expect(screen.getByText('Phiên 11').closest('[aria-current="page"]')).not.toBeNull();
  });

  it('filters sessions by title or scope', () => {
    renderRail([
      session({ id: 'a', title: 'Kiểm tra checkout' }),
      session({ id: 'b', title: 'Lỗi payment', scope: { type: 'TARGET', target_id: 'hotel-reservation' } }),
    ]);

    fireEvent.change(screen.getByRole('searchbox', { name: /tìm phiên/i }), { target: { value: 'hotel' } });

    expect(screen.queryByText('Kiểm tra checkout')).not.toBeInTheDocument();
    expect(screen.getByText('Lỗi payment')).toBeInTheDocument();
  });

  it('loads older sessions from the server when more pages exist', () => {
    const onLoadMore = vi.fn();
    renderRail([session({ id: 'a' })], { hasMore: true, onLoadMore });

    fireEvent.click(screen.getByRole('button', { name: /tải thêm phiên cũ hơn/i }));

    expect(onLoadMore).toHaveBeenCalledTimes(1);
  });
});

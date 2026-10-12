import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { AttentionBubble, TOAST_DURATION_MS } from './AttentionBubble';
import { AttentionContext, type AttentionContextValue, type AttentionToast } from './AttentionProvider';
import type { AttentionItem, AttentionSummary } from './attentionModel';

const item = (id: string, overrides: Partial<AttentionItem> = {}): AttentionItem => ({
  id,
  title: `Incident ${id}`,
  severity: 'warning',
  domain: 'service',
  predictive: false,
  openedAt: '2026-10-11T08:00:00Z',
  ...overrides,
});

const summaryOf = (items: AttentionItem[]): AttentionSummary => {
  const real = items.filter((entry) => !entry.predictive).length;
  return {
    items,
    total: { real, predictive: items.length - real },
    byDomain: { its: { real: 0, predictive: 0 }, service: { real: 0, predictive: 0 } },
  };
};

function renderBubble(value: Partial<AttentionContextValue>, path = '/dashboard') {
  const context: AttentionContextValue = {
    summary: summaryOf([]),
    isError: false,
    toasts: [],
    dismissToast: vi.fn(),
    ...value,
  };
  render(
    <MemoryRouter initialEntries={[path]}>
      <AttentionContext.Provider value={context}>
        <AttentionBubble />
      </AttentionContext.Provider>
    </MemoryRouter>,
  );
  return context;
}

const bubble = () => screen.getByRole('button', { name: /mở danh sách sự cố/i });

describe('AttentionBubble', () => {
  afterEach(() => {
    cleanup();
    vi.useRealTimers();
  });

  it('renders nothing without a provider', () => {
    const { container } = render(
      <MemoryRouter>
        <AttentionBubble />
      </MemoryRouter>,
    );
    expect(container).toBeEmptyDOMElement();
  });

  it('is muted with a check when nothing is open', () => {
    renderBubble({});
    expect(bubble()).toHaveAttribute('data-tone', 'clear');
    expect(bubble()).toHaveAccessibleName('Không có sự cố đang mở. Mở danh sách sự cố');
  });

  it('is red and shows both counts when real and predictive incidents are open', () => {
    renderBubble({ summary: summaryOf([item('a'), item('b'), item('c', { predictive: true })]) });
    expect(bubble()).toHaveAttribute('data-tone', 'real');
    expect(bubble()).toHaveTextContent('2▲1');
    expect(bubble()).toHaveAccessibleName('2 sự cố, 1 cảnh báo sớm. Mở danh sách sự cố');
  });

  it('is amber when only predictive incidents are open', () => {
    renderBubble({ summary: summaryOf([item('c', { predictive: true })]) });
    expect(bubble()).toHaveAttribute('data-tone', 'predictive');
  });

  it('shows an error tone when incidents cannot be loaded', () => {
    renderBubble({ summary: null, isError: true });
    expect(bubble()).toHaveAttribute('data-tone', 'error');
    expect(bubble()).toHaveAccessibleName('Không tải được sự cố. Mở danh sách sự cố');
  });

  it('is lifted above the chat composer on assistant routes', () => {
    renderBubble({}, '/assistant/123');
    expect(bubble().parentElement).toHaveClass('is-lifted');
  });

  it('opens a panel listing at most six incidents with links, and closes on Escape', () => {
    const items = ['a', 'b', 'c', 'd', 'e', 'f', 'g'].map((id) => item(id));
    items[0] = item('a', { domain: 'its', predictive: true, title: 'Tủ CAB-03 dự báo quá nhiệt' });
    renderBubble({ summary: summaryOf(items) });

    fireEvent.click(bubble());
    const panel = screen.getByRole('region', { name: 'Sự cố đang mở' });
    const links = within(panel).getAllByRole('link');
    expect(links).toHaveLength(7); // 6 incidents + "Xem tất cả"
    expect(links[0]).toHaveAttribute('href', '/incidents/a');
    expect(links[0]).toHaveTextContent('Tủ CAB-03 dự báo quá nhiệt');
    expect(links[0]).toHaveTextContent('ITS');
    expect(links[0]).toHaveTextContent('Cảnh báo sớm');
    expect(within(panel).getByRole('link', { name: 'Xem tất cả' })).toHaveAttribute('href', '/');
    expect(bubble()).toHaveAttribute('aria-expanded', 'true');

    fireEvent.keyDown(window, { key: 'Escape' });
    expect(screen.queryByRole('region', { name: 'Sự cố đang mở' })).not.toBeInTheDocument();
  });

  it('closes the panel on an outside click', () => {
    renderBubble({ summary: summaryOf([item('a')]) });
    fireEvent.click(bubble());
    fireEvent.mouseDown(document.body);
    expect(screen.queryByRole('region', { name: 'Sự cố đang mở' })).not.toBeInTheDocument();
  });

  it('renders toast headings per change kind', () => {
    const toasts: AttentionToast[] = [
      { key: 't1', kind: 'opened', item: item('a', { severity: 'critical' }) },
      { key: 't2', kind: 'opened', item: item('b', { predictive: true, domain: 'its' }) },
      { key: 't3', kind: 'escalated', item: item('c', { domain: 'its' }) },
    ];
    renderBubble({ toasts });

    expect(screen.getByRole('alert')).toHaveTextContent('Sự cố · CRITICAL');
    const statuses = screen.getAllByRole('status');
    expect(statuses[0]).toHaveTextContent('Cảnh báo sớm');
    expect(statuses[0]).toHaveAttribute('data-tone', 'predictive');
    expect(statuses[1]).toHaveTextContent('Dự báo đã thành sự cố');
    expect(statuses[1]).toHaveAttribute('data-tone', 'real');
  });

  it('dismisses a toast through its close button and links to the incident', () => {
    const context = renderBubble({ toasts: [{ key: 't1', kind: 'opened', item: item('a') }] });
    const toast = screen.getByRole('status');
    expect(within(toast).getByRole('link', { name: 'Xem' })).toHaveAttribute('href', '/incidents/a');

    fireEvent.click(within(toast).getByRole('button', { name: 'Đóng thông báo' }));
    expect(context.dismissToast).toHaveBeenCalledWith('t1');
  });

  it('auto-dismisses a toast after the toast duration', () => {
    vi.useFakeTimers();
    const context = renderBubble({ toasts: [{ key: 't1', kind: 'opened', item: item('a') }] });

    act(() => vi.advanceTimersByTime(TOAST_DURATION_MS - 1));
    expect(context.dismissToast).not.toHaveBeenCalled();
    act(() => vi.advanceTimersByTime(1));
    expect(context.dismissToast).toHaveBeenCalledWith('t1');
  });
});

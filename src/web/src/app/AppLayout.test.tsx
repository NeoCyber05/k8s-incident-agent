import { cleanup, render, screen, fireEvent, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, describe, it, expect, vi, beforeEach } from 'vitest';
import { BrowserRouter } from 'react-router-dom';
import { AppLayout } from './AppLayout';

const { fetchAlerts } = vi.hoisted(() => ({
  fetchAlerts: vi.fn(),
}));

vi.mock('../api/client', () => ({ fetchAlerts }));

describe('AppLayout', () => {
  const renderLayout = () => {
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });

    return render(
      <QueryClientProvider client={queryClient}>
        <BrowserRouter>
          <AppLayout />
        </BrowserRouter>
      </QueryClientProvider>
    );
  };

  beforeEach(() => {
    vi.clearAllMocks();
    vi.stubGlobal('matchMedia', (query: string) => ({
      matches: false,
      media: query,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    }));
    localStorage.clear();
    fetchAlerts.mockResolvedValue({ items: [], total: 3 });
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it('groups the preserved application routes under the operational navigation labels', () => {
    renderLayout();

    expect(screen.getByRole('heading', { name: 'Vận hành' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Kiểm thử' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Hệ thống' })).toBeInTheDocument();

    const navigation = screen.getByRole('navigation', { name: 'Điều hướng chính' });
    expect(within(navigation).getByRole('region', { name: 'Vận hành' })).toHaveAttribute('aria-labelledby', 'sidebar-group-operations');
    expect(within(navigation).getByRole('region', { name: 'Kiểm thử' })).toHaveAttribute('aria-labelledby', 'sidebar-group-testing');
    expect(within(navigation).getByRole('region', { name: 'Hệ thống' })).toHaveAttribute('aria-labelledby', 'sidebar-group-system');

    expect(screen.getByRole('link', { name: /tổng quan/i })).toHaveAttribute('href', '/dashboard');
    expect(screen.getByRole('link', { name: /sự cố/i })).toHaveAttribute('href', '/');
    expect(screen.getByRole('link', { name: /mô phỏng/i })).toHaveAttribute('href', '/lab');
    expect(screen.getByRole('link', { name: /integrations/i })).toHaveAttribute('href', '/integrations');
    expect(screen.getByRole('link', { name: /trợ lý ai/i })).toHaveAttribute('href', '/assistant');

    const opGroup = within(navigation).getByRole('region', { name: 'Vận hành' });
    const opLinks = within(opGroup).getAllByRole('link');
    expect(opLinks.map((l) => l.textContent?.trim())).toEqual([
      'Sự cố',
      'Tổng quan',
      'Bản đồ ITS',
      'Thiết bị ITS',
      'Mục tiêu vận hành',
      'Trợ lý AI',
    ]);
  });

  it('persists a desktop sidebar collapse choice under the dedicated key', () => {
    renderLayout();

    fireEvent.click(screen.getByRole('button', { name: /thu gọn thanh điều hướng/i }));

    expect(localStorage.getItem('aiops.sidebar.collapsed')).toBe('true');
    expect(screen.getByRole('button', { name: /mở rộng thanh điều hướng/i })).toBeInTheDocument();
  });

  it('hides the desktop collapse control when the tablet rail is forced', () => {
    vi.stubGlobal('matchMedia', (query: string) => ({
      matches: query === '(max-width: 1120px)',
      media: query,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    }));

    renderLayout();

    expect(screen.queryByRole('button', { name: /thanh điều hướng/i })).not.toBeInTheDocument();
  });

  it('closes the mobile navigation drawer through its close control and Escape', () => {
    renderLayout();

    fireEvent.click(screen.getByRole('button', { name: /mở điều hướng/i }));
    expect(screen.getByRole('dialog', { name: /điều hướng/i })).toBeInTheDocument();

    fireEvent.keyDown(window, { key: 'Escape' });
    expect(screen.queryByRole('dialog', { name: /điều hướng/i })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /mở điều hướng/i }));
    fireEvent.click(screen.getByRole('button', { name: /đóng điều hướng/i }));
    expect(screen.queryByRole('dialog', { name: /điều hướng/i })).not.toBeInTheDocument();
  });

  it('collapses the sidebar from the keyboard-focusable control', () => {
    renderLayout();

    const collapse = screen.getByRole('button', { name: /thu gọn thanh điều hướng/i });
    collapse.focus();
    expect(collapse).toHaveFocus();
    fireEvent.click(collapse);

    const expand = screen.getByRole('button', { name: /mở rộng thanh điều hướng/i });
    expect(expand).toBeInTheDocument();
    expand.focus();
    expect(expand).toHaveFocus();
  });

  it('returns focus to the drawer trigger after Escape and the close control', () => {
    renderLayout();

    const trigger = screen.getByRole('button', { name: /mở điều hướng/i });
    trigger.focus();
    fireEvent.click(trigger);
    expect(screen.getByRole('dialog', { name: /điều hướng/i })).toBeInTheDocument();

    fireEvent.keyDown(window, { key: 'Escape' });
    expect(screen.queryByRole('dialog', { name: /điều hướng/i })).not.toBeInTheDocument();
    expect(trigger).toHaveFocus();

    fireEvent.click(trigger);
    fireEvent.click(screen.getByRole('button', { name: /đóng điều hướng/i }));
    expect(screen.queryByRole('dialog', { name: /điều hướng/i })).not.toBeInTheDocument();
    expect(trigger).toHaveFocus();
  });

  it('does not open EventSource or parse SSE payloads inside AppLayout', () => {
    const EventSourceSpy = vi.fn(function MockEventSource(this: { url: string }, url: string) {
      this.url = url;
    });
    EventSourceSpy.prototype.addEventListener = vi.fn();
    EventSourceSpy.prototype.removeEventListener = vi.fn();
    EventSourceSpy.prototype.close = vi.fn();
    vi.stubGlobal('EventSource', EventSourceSpy);

    renderLayout();

    expect(EventSourceSpy).not.toHaveBeenCalled();
  });

  it('keeps the incident badge honest while its overview is loading or unavailable', async () => {
    fetchAlerts.mockImplementation(() => new Promise(() => undefined));
    const { unmount } = renderLayout();

    expect(screen.getByText('Đang tải cảnh báo')).toBeInTheDocument();
    expect(screen.queryByText('0 sự cố mở')).not.toBeInTheDocument();

    unmount();
    fetchAlerts.mockRejectedValue(new Error('network unavailable'));
    renderLayout();

    expect(await screen.findByText('Không tải được cảnh báo')).toBeInTheDocument();
    expect(screen.queryByText('0 sự cố mở')).not.toBeInTheDocument();
  });

  it('shares one overview request between the desktop sidebar and mobile drawer', async () => {
    fetchAlerts.mockImplementation(() => new Promise(() => undefined));
    renderLayout();
    fireEvent.click(screen.getByRole('button', { name: /mở điều hướng/i }));

    await waitFor(() => expect(fetchAlerts).toHaveBeenCalledWith({ status: 'FIRING', limit: 1 }));
    expect(fetchAlerts).toHaveBeenCalledTimes(1);
  });

  it('presents simulations as the top-level product area, not AIOpsLAB', () => {
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <BrowserRouter>
          <AppLayout />
        </BrowserRouter>
      </QueryClientProvider>
    );

    expect(screen.getByRole('heading', { name: 'AIOps' })).toBeInTheDocument();

    const alertsNav = screen.getByRole('link', { name: /sự cố/i });
    expect(alertsNav).toBeInTheDocument();
    expect(alertsNav).toHaveAttribute('href', '/');

    const dashboardNav = screen.getByRole('link', { name: /tổng quan/i });
    expect(dashboardNav).toBeInTheDocument();
    expect(dashboardNav).toHaveAttribute('href', '/dashboard');

    const labNav = screen.getByRole('link', { name: /mô phỏng/i });
    expect(labNav).toBeInTheDocument();
    expect(labNav).toHaveAttribute('href', '/lab');

    expect(screen.getByText(/telemetry trực tiếp/i)).toBeInTheDocument();
  });
});

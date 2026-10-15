import { cleanup, render, screen, fireEvent, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, describe, it, expect, vi, beforeEach } from 'vitest';
import { BrowserRouter } from 'react-router-dom';
import { AppLayout } from './AppLayout';

const { fetchAlerts } = vi.hoisted(() => ({
  fetchAlerts: vi.fn(),
}));

vi.mock('../api/client', () => ({ fetchAlerts }));

const jsonResponse = (body: unknown) =>
  Promise.resolve(new Response(JSON.stringify(body), { status: 200, headers: { 'Content-Type': 'application/json' } }));

function stubIncidentApis(incidents: unknown[] = [], its: unknown[] = []) {
  vi.stubGlobal(
    'fetch',
    vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.startsWith('/api/v1/its/incidents')) return jsonResponse({ incidents: its });
      if (url.startsWith('/api/v1/incidents')) return jsonResponse({ items: incidents, next_cursor: null, total: incidents.length });
      return jsonResponse({});
    }),
  );
}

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
    sessionStorage.clear();
    stubIncidentApis();
    fetchAlerts.mockResolvedValue({ items: [], total: 3 });
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it('shows ITS-focused routes under the operational navigation labels', () => {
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
    expect(screen.queryByRole('link', { name: /integrations/i })).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: /trợ lý ai/i })).toHaveAttribute('href', '/assistant');
    expect(screen.getByRole('link', { name: 'Provider' })).toHaveAttribute('href', '/settings/ai');

    const opGroup = within(navigation).getByRole('region', { name: 'Vận hành' });
    const opLinks = within(opGroup).getAllByRole('link');
    expect(opLinks.map((l) => l.textContent?.trim())).toEqual([
      'Sự cố',
      'Tổng quan',
      'Bản đồ ITS',
      'Thiết bị ITS',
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
    const drawer = screen.getByRole('dialog', { name: /điều hướng/i });
    expect(drawer).toBeInTheDocument();
    expect(within(drawer).queryByRole('link', { name: 'Dịch vụ Cloud' })).not.toBeInTheDocument();
    expect(within(drawer).queryByRole('link', { name: 'Mục tiêu vận hành' })).not.toBeInTheDocument();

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

  it('marks ITS navigation with attention dots and shows the incident bubble', async () => {
    const openIncident = (id: string) => ({
      id,
      title: `Incident ${id}`,
      status: 'OPEN',
      current_severity: 'warning',
      primary_subject: { kind: 'application', id: null, display_name: id },
      alert_count: 1,
      opened_at: '2026-10-11T08:00:00Z',
      last_operational_activity_at: '2026-10-11T08:00:00Z',
      activity_time_estimated: false,
      session_id: null,
      correlation_rule_label: 'fingerprint',
    });
    stubIncidentApis(
      [openIncident('cab'), openIncident('svc')],
      [{ incident_id: 'cab', title: 'ITS cab', status: 'OPEN', opened_at: null, sites: [], root_nodes: [], roots: [], symptom_count: 0, root_alerts: [], blast_radius: null, updated_at: null, predictive: true }],
    );

    renderLayout();

    const navigation = screen.getByRole('navigation', { name: 'Điều hướng chính' });
    const incidentsLink = within(navigation).getByRole('link', { name: 'Sự cố' });
    expect(await within(incidentsLink).findByRole('img', { name: '1 sự cố, 1 cảnh báo sớm' })).toBeInTheDocument();
    expect(within(within(navigation).getByRole('link', { name: 'Bản đồ ITS' })).getByRole('img', { name: '1 cảnh báo sớm' })).toBeInTheDocument();
    expect(within(navigation).queryByRole('link', { name: 'Dịch vụ Cloud' })).not.toBeInTheDocument();
    expect(within(within(navigation).getByRole('link', { name: 'Thiết bị ITS' })).getByRole('img', { name: '1 cảnh báo sớm' })).toBeInTheDocument();
    expect(within(navigation).queryByRole('link', { name: 'Mục tiêu vận hành' })).not.toBeInTheDocument();
    expect(within(within(navigation).getByRole('link', { name: 'Tổng quan' })).queryByRole('img')).not.toBeInTheDocument();

    expect(screen.getByRole('button', { name: '1 sự cố, 1 cảnh báo sớm. Mở danh sách sự cố' })).toHaveAttribute('data-tone', 'real');
  });
});

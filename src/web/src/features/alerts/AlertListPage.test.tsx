import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, it, expect, vi } from 'vitest';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { BrowserRouter } from 'react-router-dom';
import { AlertListPage } from './AlertListPage';

const { fetchAlerts } = vi.hoisted(() => ({
  fetchAlerts: vi.fn(),
}));

vi.mock('../../api/client', () => ({ fetchAlerts }));

const alertResponse = {
  items: [
    {
      id: 'alert-1',
      fingerprint: 'fp-1',
      alert_name: 'HighErrorRate',
      service: 'sample-service',
      environment: 'development',
      severity: 'critical',
      status: 'FIRING',
      starts_at: '2026-08-26T10:00:00Z',
      ends_at: null,
      labels: { service: 'sample-service' },
      annotations: { summary: 'High error rate detected' },
      received_at: '2026-08-26T10:00:05Z',
      version: 1,
    },
  ],
  total: 1,
};

function renderList(path = '/') {
  window.history.replaceState({}, '', path);
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <AlertListPage />
      </BrowserRouter>
    </QueryClientProvider>,
  );
}

describe('AlertListPage', () => {
  beforeEach(() => {
    window.history.replaceState({}, '', '/');
    fetchAlerts.mockReset();
    fetchAlerts.mockResolvedValue(alertResponse);
  });

  it('renders operational summary and alert items', async () => {
    renderList();

    expect(screen.getByRole('heading', { level: 1, name: 'Cảnh báo' })).toBeInTheDocument();
    expect(screen.getByText('Vận hành')).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Tổng quan cảnh báo' })).toBeInTheDocument();
    expect(await screen.findByText('HighErrorRate')).toBeInTheDocument();
    expect(screen.getByText('sample-service')).toBeInTheDocument();
  });

  it('does not render legacy simulation hub or quick simulation actions', async () => {
    renderList();

    await screen.findByText('HighErrorRate');

    expect(screen.queryByRole('button', { name: /bắn cảnh báo tức thì/i })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /mô phỏng lỗi sample/i })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /mở trung tâm mô phỏng/i })).not.toBeInTheDocument();
  });

  it('links to the simulation workspace without naming one suite as the product', async () => {
    renderList();

    await screen.findByText('HighErrorRate');

    const simulationLink = screen.getByRole('link', { name: /mở mô phỏng/i });
    expect(simulationLink).toBeInTheDocument();
    expect(simulationLink).toHaveAttribute('href', '/lab');
  });

  it('presents backend alert states in clear Vietnamese', async () => {
    renderList();

    await screen.findByText('HighErrorRate');

    expect(screen.getAllByText('Đang xảy ra').length).toBeGreaterThan(0);
    expect(screen.queryByText('FIRING')).not.toBeInTheDocument();
  });

  it('groups the live incident totals in a named operational summary', async () => {
    renderList();

    await screen.findByText('HighErrorRate');
    const summary = screen.getByRole('region', { name: 'Tổng quan cảnh báo' });

    expect(within(summary).getByText('Đang xảy ra')).toBeInTheDocument();
    expect(within(summary).getByText('Nghiêm trọng')).toBeInTheDocument();
    expect(within(summary).getByText('Đã khôi phục')).toBeInTheDocument();
  });

  it('uses the shared list query key with URL-compatible empty filters', async () => {
    renderList();

    await screen.findByText('HighErrorRate');

    expect(fetchAlerts).toHaveBeenCalledWith({});
  });

  it('makes the primary identity cell a link to the investigation workspace', async () => {
    renderList();

    const identity = await screen.findByRole('link', { name: /HighErrorRate/ });
    expect(identity).toHaveAttribute('href', '/alerts/alert-1');
  });

  it('writes severity and status filters into the URL and matching query', async () => {
    renderList();
    await screen.findByText('HighErrorRate');

    fireEvent.change(screen.getByLabelText('Mức độ'), { target: { value: 'critical' } });
    expect(window.location.search).toContain('severity=critical');

    fireEvent.change(screen.getByLabelText('Trạng thái'), { target: { value: 'FIRING' } });
    expect(window.location.search).toContain('severity=critical');
    expect(window.location.search).toContain('status=FIRING');

    await waitFor(() => {
      expect(fetchAlerts).toHaveBeenCalledWith({ severity: 'critical', status: 'FIRING' });
    });
  });

  it('keeps URL-backed filters after rerender', async () => {
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    const ui = (
      <QueryClientProvider client={queryClient}>
        <BrowserRouter>
          <AlertListPage />
        </BrowserRouter>
      </QueryClientProvider>
    );

    const { rerender } = render(ui);
    await screen.findByText('HighErrorRate');

    fireEvent.change(screen.getByLabelText('Mức độ'), { target: { value: 'critical' } });
    expect(window.location.search).toContain('severity=critical');

    rerender(ui);

    expect(screen.getByLabelText('Mức độ')).toHaveValue('critical');
    await waitFor(() => {
      expect(fetchAlerts).toHaveBeenCalledWith({ severity: 'critical' });
    });
  });

  it('restores filters from the shareable URL', async () => {
    renderList('/?severity=critical&status=FIRING');

    expect(await screen.findByLabelText('Mức độ')).toHaveValue('critical');
    expect(screen.getByLabelText('Trạng thái')).toHaveValue('FIRING');
    await waitFor(() => {
      expect(fetchAlerts).toHaveBeenCalledWith({ severity: 'critical', status: 'FIRING' });
    });
  });

  it('removes empty filter keys from the URL', async () => {
    renderList('/?severity=critical');
    expect(await screen.findByLabelText('Mức độ')).toHaveValue('critical');

    fireEvent.change(screen.getByLabelText('Mức độ'), { target: { value: '' } });
    expect(window.location.search).not.toContain('severity');
    await waitFor(() => {
      expect(fetchAlerts).toHaveBeenCalledWith({});
    });
  });

  it('drops unknown inbound severity values from the query key and select', async () => {
    renderList('/?severity=nope');

    expect(await screen.findByLabelText('Mức độ')).toHaveValue('');
    await waitFor(() => {
      expect(fetchAlerts).toHaveBeenCalledWith({});
    });
    expect(fetchAlerts).not.toHaveBeenCalledWith(expect.objectContaining({ severity: 'nope' }));
  });

  it('does not treat non-canonical severity casing as a valid filter', async () => {
    renderList('/?severity=CRITICAL');

    expect(await screen.findByLabelText('Mức độ')).toHaveValue('');
    await waitFor(() => {
      expect(fetchAlerts).toHaveBeenCalledWith({});
    });
    expect(fetchAlerts).not.toHaveBeenCalledWith(expect.objectContaining({ severity: 'CRITICAL' }));
    expect(fetchAlerts).not.toHaveBeenCalledWith(expect.objectContaining({ severity: 'critical' }));
  });

  it('shows a loading state panel while the list is fetching', () => {
    fetchAlerts.mockImplementation(() => new Promise(() => {}));
    renderList();

    expect(screen.getByRole('status')).toHaveAttribute('data-state', 'loading');
  });

  it('shows a filtered-empty state when the query returns no incidents', async () => {
    fetchAlerts.mockResolvedValue({ items: [], total: 0 });
    renderList('/?severity=critical');

    expect(await screen.findByText(/không có cảnh báo phù hợp/i)).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveAttribute('data-state', 'empty');
  });

  it('shows a fetch error with retry', async () => {
    fetchAlerts.mockRejectedValueOnce(new Error('network down'));
    renderList();

    const error = await screen.findByRole('alert');
    expect(error).toHaveAttribute('data-state', 'error');

    fetchAlerts.mockResolvedValue(alertResponse);
    const retry = screen.getByRole('button', { name: /thử lại/i });
    retry.focus();
    expect(retry).toHaveFocus();
    fireEvent.click(retry);
    expect(await screen.findByText('HighErrorRate')).toBeInTheDocument();
  });

  it('exposes filters and severity as keyboard-visible text, not hover-only cues', async () => {
    renderList();
    await screen.findByText('HighErrorRate');

    const severity = screen.getByLabelText('Mức độ');
    const status = screen.getByLabelText('Trạng thái');
    severity.focus();
    expect(severity).toHaveFocus();
    status.focus();
    expect(status).toHaveFocus();

    expect(screen.getAllByText('Nghiêm trọng').length).toBeGreaterThan(0);
    expect(screen.getAllByText('Đang xảy ra').length).toBeGreaterThan(0);
    expect(screen.queryByText('critical')).not.toBeInTheDocument();
  });
});

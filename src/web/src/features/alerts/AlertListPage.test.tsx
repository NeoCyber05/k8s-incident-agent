import { render, screen, within } from '@testing-library/react';
import { describe, it, expect, vi } from 'vitest';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { BrowserRouter } from 'react-router-dom';
import { AlertListPage } from './AlertListPage';

vi.mock('../../api/client', () => ({
  fetchAlerts: vi.fn().mockResolvedValue({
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
  }),
}));

describe('AlertListPage', () => {
  const renderComponent = () => {
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    return render(
      <QueryClientProvider client={queryClient}>
        <BrowserRouter>
          <AlertListPage />
        </BrowserRouter>
      </QueryClientProvider>
    );
  };

  it('renders operational summary and alert items', async () => {
    renderComponent();

    expect(screen.getByRole('region', { name: 'Tổng quan sự cố' })).toBeInTheDocument();
    expect(await screen.findByText('HighErrorRate')).toBeInTheDocument();
    expect(screen.getByText('sample-service')).toBeInTheDocument();
  });

  it('does not render legacy simulation hub or quick simulation actions', async () => {
    renderComponent();

    await screen.findByText('HighErrorRate');

    expect(screen.queryByRole('button', { name: /bắn cảnh báo tức thì/i })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /mô phỏng lỗi sample/i })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /mở trung tâm mô phỏng/i })).not.toBeInTheDocument();
  });

  it('links to the simulation workspace without naming one suite as the product', async () => {
    renderComponent();

    await screen.findByText('HighErrorRate');

    const simulationLink = screen.getByRole('link', { name: /mở mô phỏng/i });
    expect(simulationLink).toBeInTheDocument();
    expect(simulationLink).toHaveAttribute('href', '/lab');
  });

  it('presents backend alert states in clear Vietnamese', async () => {
    renderComponent();

    await screen.findByText('HighErrorRate');

    expect(screen.getAllByText('Đang xảy ra').length).toBeGreaterThan(0);
    expect(screen.queryByText('FIRING')).not.toBeInTheDocument();
  });

  it('groups the live incident totals in a named operational summary', async () => {
    renderComponent();

    await screen.findByText('HighErrorRate');
    const summary = screen.getByRole('region', { name: 'Tổng quan sự cố' });

    expect(within(summary).getByText('Đang xảy ra')).toBeInTheDocument();
    expect(within(summary).getByText('Nghiêm trọng')).toBeInTheDocument();
    expect(within(summary).getByText('Đã khôi phục')).toBeInTheDocument();
  });
});

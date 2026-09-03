import { render, screen } from '@testing-library/react';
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
  triggerSimulation: vi.fn().mockResolvedValue({ status: 'started', mode: 'instant', message: 'Ok' }),
  fetchBenchmarkScenarios: vi.fn().mockResolvedValue({ items: [], total: 0 }),
  triggerBenchmarkSimulation: vi.fn().mockResolvedValue({ status: 'success', message: 'Ok', accepted: 1 }),
}));

describe('AlertListPage', () => {
  it('renders alert list title and alert items', async () => {
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });

    render(
      <QueryClientProvider client={queryClient}>
        <BrowserRouter>
          <AlertListPage />
        </BrowserRouter>
      </QueryClientProvider>
    );

    expect(screen.getByText(/AIOps — Alert & RCA Workspace/i)).toBeInTheDocument();
    expect(await screen.findByText('HighErrorRate')).toBeInTheDocument();
    expect(screen.getByText('sample-service')).toBeInTheDocument();
  });
});

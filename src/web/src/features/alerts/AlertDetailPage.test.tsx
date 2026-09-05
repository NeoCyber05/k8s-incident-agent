import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';
import { AlertDetailPage } from './AlertDetailPage';

vi.mock('../../api/client', () => ({
  fetchAlertDetail: vi.fn().mockResolvedValue({
    id: 'alert-1',
    fingerprint: 'fp-1',
    alert_name: 'AIOpsLabHighCpu',
    service: 'adservice',
    environment: 'production',
    severity: 'warning',
    status: 'FIRING',
    starts_at: '2026-09-04T06:37:21Z',
    ends_at: null,
    received_at: '2026-09-04T06:37:21Z',
    version: 1,
    labels: {
      alertname: 'AIOpsLabHighCpu',
      service: 'adservice',
      benchmark_suite: 'aiopslab',
      benchmark_run_id: 'run-internal-id',
    },
    annotations: {
      summary: 'Ad service CPU usage and gRPC response latency rise sharply.',
      runbook_hint: 'inspect_benchmark_high_cpu',
    },
  }),
  reanalyzeAlert: vi.fn(),
}));

vi.mock('../dashboard/api', () => ({
  fetchTelemetryQueryRange: vi.fn().mockResolvedValue({ result: [] }),
}));

describe('AlertDetailPage incident profile', () => {
  it('shows actionable incident context without dumping raw labels or internal version', async () => {
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });

    render(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter initialEntries={['/alerts/alert-1']}>
          <Routes>
            <Route path="/alerts/:id" element={<AlertDetailPage />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>
    );

    expect(await screen.findByRole('heading', { name: 'AIOpsLabHighCpu' })).toBeInTheDocument();
    expect(screen.getByText('Mô phỏng · AIOpsLAB')).toBeInTheDocument();
    expect(screen.getByText('Tóm tắt cảnh báo')).toBeInTheDocument();
    expect(screen.getByText('Ad service CPU usage and gRPC response latency rise sharply.')).toBeInTheDocument();
    expect(screen.getByText('Runbook gợi ý')).toBeInTheDocument();
    expect(screen.getByText('inspect_benchmark_high_cpu')).toBeInTheDocument();
    expect(screen.getByText('Bắt đầu')).toBeInTheDocument();
    expect(screen.getByText('Tiếp nhận')).toBeInTheDocument();

    expect(screen.queryByText('Prometheus labels')).not.toBeInTheDocument();
    expect(screen.queryByText(/benchmark_suite=/)).not.toBeInTheDocument();
    expect(screen.queryByText('Phiên bản')).not.toBeInTheDocument();
    expect(screen.queryByText('Annotations')).not.toBeInTheDocument();
  });
});

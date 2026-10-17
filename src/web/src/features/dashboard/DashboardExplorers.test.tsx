import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { beforeEach, afterEach, describe, expect, it, vi } from 'vitest';
import { LokiLogExplorerView } from './LokiLogExplorerView';
import { MetricExplorerView } from './MetricExplorerView';
import * as api from './api';

vi.mock('./api', () => ({ fetchTelemetryLogs: vi.fn(), fetchTelemetryQueryRange: vi.fn() }));

function mount(ui: React.ReactElement) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>);
}

describe('Dashboard explorers', () => {
  beforeEach(() => { vi.clearAllMocks(); });
  afterEach(() => { vi.restoreAllMocks(); });

  it('applies the log time window, escapes service labels and opens the complete log record', async () => {
    const clock = vi.spyOn(Date, 'now').mockReturnValue(1700000000000);
    vi.mocked(api.fetchTelemetryLogs).mockResolvedValue({ status: 'success', query: '', count: 1, items: [
      { timestamp: '1700000000000000000', line: 'error: upstream timeout', stream: { service: 'api', level: 'error', pod: 'api-1' } },
    ] });
    mount(<LokiLogExplorerView activeServices={['api"quoted']} timeRangeMinutes={60} refreshInterval={0} />);
    fireEvent.click(await screen.findByRole('button', { name: /mở bản ghi/i }));
    const drawer = screen.getByRole('complementary', { name: 'Chi tiết bản ghi nhật ký' });
    expect(within(drawer).getByText('api-1')).toBeInTheDocument();
    expect(within(drawer).getByText('error: upstream timeout')).toBeInTheDocument();
    fireEvent.click(within(drawer).getByRole('button', { name: 'Đóng chi tiết' }));
    fireEvent.change(screen.getByLabelText('Dịch vụ'), { target: { value: 'api"quoted' } });
    await waitFor(() => expect(api.fetchTelemetryLogs).toHaveBeenLastCalledWith({
      query: '{service="api\\"quoted"}', limit: 50, start: 1699996400000000000, end: 1700000000000000000,
    }));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Làm mới' })).toBeEnabled());
    clock.mockReturnValue(1700000060000);
    fireEvent.click(screen.getByRole('button', { name: 'Làm mới' }));
    await waitFor(() => expect(api.fetchTelemetryLogs).toHaveBeenLastCalledWith(expect.objectContaining({ end: 1700000060000000000 })));
  });

  it('uses a fresh metrics time window on refresh and exposes query failures', async () => {
    const clock = vi.spyOn(Date, 'now').mockReturnValue(1700000000000);
    vi.mocked(api.fetchTelemetryQueryRange).mockResolvedValue({ status: 'success', query: '', start: 0, end: 0, step: '10s', result: [] });
    mount(<MetricExplorerView timeRangeMinutes={15} refreshInterval={0} />);
    await screen.findByText('Chưa có mẫu trong khoảng thời gian này');
    expect(api.fetchTelemetryQueryRange).toHaveBeenLastCalledWith(expect.objectContaining({ start: 1699999100, end: 1700000000 }));
    clock.mockReturnValue(1700000060000);
    vi.mocked(api.fetchTelemetryQueryRange).mockRejectedValue(new Error('source offline'));
    fireEvent.click(screen.getByRole('button', { name: 'Làm mới' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('source offline');
    expect(api.fetchTelemetryQueryRange).toHaveBeenLastCalledWith(expect.objectContaining({ end: 1700000060 }));
    expect(screen.queryByText('Chưa có mẫu trong khoảng thời gian này')).not.toBeInTheDocument();
  });
});

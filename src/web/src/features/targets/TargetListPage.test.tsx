import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { TargetListPage } from './TargetListPage';
import { fetchSloOverview } from '../slo/api';
import { fetchTarget, fetchTargets } from './api';
import { sloFixture } from '../slo/fixtures';
import type { SloOverview } from '../slo/types';

vi.mock('../slo/api', () => ({ fetchSloOverview: vi.fn() }));
vi.mock('./api', () => ({ fetchTargets: vi.fn(), fetchTarget: vi.fn() }));

const overview: SloOverview = { evaluated_at: '2026-10-12T07:00:00Z', items: [
  sloFixture,
  { ...sloFixture, application_id: 'met-app', display_name: 'Đã đạt', state: 'met' },
  { ...sloFixture, application_id: 'breached-app', display_name: 'Đã vi phạm', state: 'breached' },
  { ...sloFixture, application_id: 'missing-app', display_name: 'Thiếu tín hiệu', state: 'no_data' },
] };

function LocationProbe() {
  return <output aria-label="URL hiện tại">{useLocation().search}</output>;
}

function renderPage(url = '/targets') {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } });
  const view = render(<QueryClientProvider client={client}><MemoryRouter initialEntries={[url]}>
    <TargetListPage /><LocationProbe />
  </MemoryRouter></QueryClientProvider>);
  return { ...view, client };
}

describe('TargetListPage', () => {
  beforeEach(() => {
    vi.resetAllMocks();
    vi.mocked(fetchSloOverview).mockResolvedValue(overview);
    vi.mocked(fetchTargets).mockResolvedValue([]);
  });
  afterEach(() => { cleanup(); vi.useRealTimers(); });

  it('opens on SLO and counts applications in each of the four states', async () => {
    renderPage();
    expect(screen.getByRole('heading', { level: 1, name: 'Mục tiêu vận hành' })).toBeVisible();
    expect(screen.getByRole('button', { name: 'SLO' })).toHaveAttribute('aria-pressed', 'true');
    expect(await screen.findByRole('article', { name: 'Hotel Reservation' })).toBeVisible();
    expect(screen.getAllByRole('article')).toHaveLength(4);
    for (const label of ['Đạt mục tiêu', 'Nguy cơ', 'Vi phạm', 'Chưa có dữ liệu']) {
      const tile = screen.getByText(label, { selector: '.ui-kpi-label' }).closest('.ui-kpi')!;
      await waitFor(() => expect(tile.querySelector('.ui-kpi-value')).toHaveTextContent('1'));
    }
    expect(screen.getByText('Nguy cơ', { selector: '.ui-kpi-label' }).closest('.ui-kpi')).toHaveAttribute('data-tone', 'warn');
    expect(screen.getByText('Vi phạm', { selector: '.ui-kpi-label' }).closest('.ui-kpi')).toHaveAttribute('data-tone', 'critical');
  });

  it('shows loading without suggesting zero observed applications', () => {
    vi.mocked(fetchSloOverview).mockImplementation(() => new Promise(() => {}));
    const { container } = renderPage();
    expect(screen.getByText('Đang đánh giá SLO...')).toBeVisible();
    expect(container.querySelectorAll('.ui-kpi[data-loading=true]')).toHaveLength(4);
    expect(container.querySelector('.ui-kpi-value')).toBeNull();
  });

  it('shows registered-app empty state with known zero counts', async () => {
    vi.mocked(fetchSloOverview).mockResolvedValue({ ...overview, items: [] });
    const { container } = renderPage();
    expect(await screen.findByText('Chưa có ứng dụng nào được đăng ký')).toBeVisible();
    expect(screen.queryByRole('article')).not.toBeInTheDocument();
    expect(Array.from(container.querySelectorAll('.ui-kpi-value')).map(node => node.textContent)).toEqual(['0', '0', '0', '0']);
  });

  it('shows the initial API error and retries to load application cards', async () => {
    vi.mocked(fetchSloOverview).mockRejectedValueOnce(new Error('Không tải được SLO (HTTP 502)'));
    renderPage();
    expect(await screen.findByText('Không tải được SLO')).toBeVisible();
    expect(screen.getByText('Không tải được SLO (HTTP 502)')).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Thử lại' }));
    expect(await screen.findByRole('article', { name: 'Hotel Reservation' })).toBeVisible();
    expect(screen.queryByText('Không tải được SLO')).not.toBeInTheDocument();
  });

  it('retains cards and counts with a visible stale warning after background failure and recovers on retry', async () => {
    const { client } = renderPage();
    await screen.findByRole('article', { name: 'Hotel Reservation' });
    vi.mocked(fetchSloOverview).mockRejectedValueOnce(new Error('HTTP 503'));
    await act(async () => { await client.invalidateQueries({ queryKey: ['slo-overview'] }); });
    expect(await screen.findByText('SLO chưa được cập nhật')).toBeVisible();
    expect(screen.getByText('Đang hiển thị dữ liệu lần đánh giá trước.')).toBeVisible();
    expect(screen.getByRole('article', { name: 'Hotel Reservation' })).toBeVisible();
    expect(screen.getAllByRole('article')).toHaveLength(4);
    expect(screen.getByText('Nguy cơ', { selector: '.ui-kpi-label' }).closest('.ui-kpi')).toHaveTextContent('1');
    vi.mocked(fetchSloOverview).mockResolvedValue({ ...overview, items: [overview.items[1]] });
    fireEvent.click(screen.getByRole('button', { name: 'Thử lại' }));
    await waitFor(() => expect(screen.queryByText('SLO chưa được cập nhật')).not.toBeInTheDocument());
    expect(screen.getAllByRole('article')).toHaveLength(1);
    expect(screen.getByRole('article', { name: 'Đã đạt' })).toBeVisible();
  });

  it('preserves unrelated and repeated URL parameters when switching both tabs', async () => {
    renderPage('/targets?application=hotel&tag=a&tag=b');
    await screen.findByRole('article', { name: 'Hotel Reservation' });
    const controls = within(screen.getByRole('group', { name: 'Nội dung' }));
    fireEvent.click(controls.getByRole('button', { name: 'Hạ tầng' }));
    expect(await screen.findByText('Không có mục tiêu vận hành nào')).toBeVisible();
    expect(screen.getByLabelText('URL hiện tại')).toHaveTextContent('?application=hotel&tag=a&tag=b&tab=infra');
    fireEvent.click(controls.getByRole('button', { name: 'SLO' }));
    expect(await screen.findByRole('article', { name: 'Hotel Reservation' })).toBeVisible();
    expect(screen.getByLabelText('URL hiện tại')).toHaveTextContent('?application=hotel&tag=a&tag=b');
  });

  it('supports the infrastructure deep link', async () => {
    renderPage('/targets?tab=infra');
    expect(screen.getByRole('button', { name: 'Hạ tầng' })).toHaveAttribute('aria-pressed', 'true');
    expect(await screen.findByText('Không có mục tiêu vận hành nào')).toBeVisible();
    expect(screen.queryByText('Đạt mục tiêu', { selector: '.ui-kpi-label' })).not.toBeInTheDocument();
  });

  it('falls back to SLO for an unrecognized tab', async () => {
    renderPage('/targets?tab=other');
    expect(await screen.findByRole('article', { name: 'Hotel Reservation' })).toBeVisible();
    expect(screen.getByRole('button', { name: 'SLO' })).toHaveAttribute('aria-pressed', 'true');
  });

  it('refreshes cards every 30 seconds using an abortable SLO request', async () => {
    vi.useFakeTimers();
    renderPage();
    await act(async () => { await vi.advanceTimersByTimeAsync(10); });
    expect(screen.getByRole('article', { name: 'Hotel Reservation' })).toBeVisible();
    vi.mocked(fetchSloOverview).mockResolvedValue({ ...overview, items: [overview.items[1]] });
    await act(async () => { await vi.advanceTimersByTimeAsync(29980); });
    expect(screen.getAllByRole('article')).toHaveLength(4);
    await act(async () => { await vi.advanceTimersByTimeAsync(30); });
    expect(screen.getAllByRole('article')).toHaveLength(1);
    expect(screen.getByRole('article', { name: 'Đã đạt' })).toBeVisible();
    const request = vi.mocked(fetchSloOverview).mock.calls[1][0];
    expect(request?.signal).toBeInstanceOf(AbortSignal);
  });

  it('aborts an in-flight SLO request when leaving the SLO tab', async () => {
    let requestSignal: AbortSignal | undefined;
    vi.mocked(fetchSloOverview).mockImplementation(options => {
      requestSignal = options?.signal;
      return new Promise(() => {});
    });
    renderPage();
    fireEvent.click(screen.getByRole('button', { name: 'Hạ tầng' }));
    expect(await screen.findByText('Không có mục tiêu vận hành nào')).toBeVisible();
    expect(requestSignal?.aborted).toBe(true);
  });

  it('retains API observations and the scoped Assistant action without environment classification', async () => {
    vi.mocked(fetchTargets).mockResolvedValue([{ target_id: 'custom/a?b', application_id: 'custom-service', namespace: 'app-ns', observed_state: 'ready', observed_at: null }]);
    vi.mocked(fetchTarget).mockResolvedValue({ target_id: 'custom/a?b', application_id: 'custom-service', cluster: 'api-cluster', namespace: 'app-ns', frontend_url: 'https://gateway.example', telemetry_source_id: 's', service_ids: [], observed_state: 'ready', observed_at: null, target_generation: 'g', allowed_operations: [] });
    const view = renderPage();
    await screen.findByRole('article', { name: 'Hotel Reservation' });
    fireEvent.click(screen.getByRole('button', { name: 'Hạ tầng' }));
    const card = await screen.findByRole('article', { name: 'custom-service' });
    expect(await within(card).findByText('Chưa có dữ liệu workloads')).toBeVisible();
    expect(within(card).getByRole('link', { name: 'Điều tra với Trợ lý AI' })).toHaveAttribute('href', '/assistant?target=custom%2Fa%3Fb');
    expect(view.container.textContent).not.toMatch(/\b(production|lab|sandbox|local|simulation|fixture)\b/i);
    expect(view.container.textContent).not.toMatch(/kind-kind|32010|1\/1 Ready|Healthy/);
  });
});

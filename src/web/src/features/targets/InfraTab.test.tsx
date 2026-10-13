import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { InfraTab } from './InfraTab';

const summary = {
  target_id: 'target one/&', application_id: 'api-app', namespace: 'custom-ns',
  observed_state: 'degraded', observed_at: '2026-10-13T07:00:00Z',
};
const context = {
  ...summary, cluster: 'custom-cluster', frontend_url: 'https://app.example:8443/',
  telemetry_source_id: 'custom-source', service_ids: ['gateway', 'worker'],
  target_generation: 'g7', allowed_operations: [],
  workloads: [{ name: 'gateway', ready: true }, { name: 'worker', ready: false }],
  endpoints: [{ name: 'gateway', port: 8800, gateway_port: 32123, ready: true, url: 'https://app.example:8443/' }],
  telemetry_source: { source_id: 'custom-source', prometheus_url: 'https://metrics.example/', loki_url: 'http://logs.example/', alertmanager_url: 'http://alerts.example/', cluster: 'custom-cluster' },
};
const json = (value: unknown) => new Response(JSON.stringify(value));
let client: QueryClient;

const renderTab = () => {
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<MemoryRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}><QueryClientProvider client={client}><InfraTab /></QueryClientProvider></MemoryRouter>);
};

beforeEach(() => {
  vi.stubGlobal('fetch', vi.fn(async (url: string) => {
    if (url === '/api/v1/targets') return json([summary]);
    if (url === '/api/v1/targets/target%20one%2F%26') return json(context);
    return new Response('', { status: 404 });
  }));
});
afterEach(() => { client?.clear(); vi.unstubAllGlobals(); });

it('renders actual target API fields and retains the encoded Assistant action', async () => {
  renderTab();
  const card = await screen.findByRole('article', { name: 'api-app' });
  expect(within(card).getByText('degraded')).toBeVisible();
  expect(await within(card).findByText('1/2 sẵn sàng')).toBeVisible();
  expect(within(card).getByText('custom-cluster / custom-ns')).toBeVisible();
  expect(within(card).getByText('worker').closest('li')).toHaveAttribute('data-ready', 'false');
  expect(within(card).getByRole('link', { name: 'gateway' })).toHaveAttribute('href', 'https://app.example:8443/');
  expect(within(card).getByText('8800')).toBeVisible();
  expect(within(card).getByText('32123')).toBeVisible();
  expect(within(card).getByRole('link', { name: 'Prometheus' })).toHaveAttribute('href', 'https://metrics.example/');
  expect(within(card).getByRole('link', { name: 'Điều tra với Trợ lý AI' })).toHaveAttribute('href', '/assistant?target=target%20one%2F%26');
  expect(screen.queryByText('kind-kind')).not.toBeInTheDocument();
});

it('shows loading until the target list is available', () => {
  vi.stubGlobal('fetch', vi.fn(() => new Promise(() => {})));
  renderTab();
  expect(screen.getByText('Đang tải hạ tầng...')).toBeVisible();
});

it('shows an explicit empty target list', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => json([])));
  renderTab();
  expect(await screen.findByText('Không có mục tiêu vận hành nào')).toBeVisible();
});

it('retries a failed target list and displays recovered API observations', async () => {
  let failed = true;
  vi.stubGlobal('fetch', vi.fn(async (url: string) => {
    if (url === '/api/v1/targets') return failed ? new Response('', { status: 503 }) : json([summary]);
    return json(context);
  }));
  renderTab();
  expect(await screen.findByRole('alert')).toHaveTextContent('Không thể tải danh sách mục tiêu');
  failed = false;
  fireEvent.click(screen.getByRole('button', { name: 'Thử lại' }));
  expect(await screen.findByText('1/2 sẵn sàng')).toBeVisible();
});

it('retries a failed context instead of leaving the card loading forever', async () => {
  let failed = true;
  vi.stubGlobal('fetch', vi.fn(async (url: string) => {
    if (url === '/api/v1/targets') return json([summary]);
    return failed ? new Response('', { status: 503 }) : json(context);
  }));
  renderTab();
  const card = await screen.findByRole('article', { name: 'api-app' });
  expect(await within(card).findByRole('alert')).toHaveTextContent('Không thể tải chi tiết mục tiêu');
  expect(within(card).queryByText('Đang tải chi tiết…')).not.toBeInTheDocument();
  failed = false;
  fireEvent.click(within(card).getByRole('button', { name: 'Thử lại' }));
  expect(await within(card).findByText('1/2 sẵn sàng')).toBeVisible();
});

it('marks absent workloads, endpoints and timestamps as unknown', async () => {
  vi.stubGlobal('fetch', vi.fn(async (url: string) => json(url === '/api/v1/targets'
    ? [{ ...summary, observed_at: null }]
    : { ...context, observed_at: null, workloads: undefined, endpoints: undefined, telemetry_source: null })));
  renderTab();
  expect(await screen.findByText('Chưa có dữ liệu workloads')).toBeVisible();
  expect(screen.getByText('Chưa có dữ liệu endpoints')).toBeVisible();
  expect(screen.getByText('Chưa có thời điểm quan sát')).toBeVisible();
  expect(screen.queryByText('0/0 sẵn sàng')).not.toBeInTheDocument();
  expect(screen.queryByText(/Invalid Date/)).not.toBeInTheDocument();
});

it('distinguishes known empty arrays from missing observations', async () => {
  vi.stubGlobal('fetch', vi.fn(async (url: string) => json(url === '/api/v1/targets'
    ? [summary] : { ...context, workloads: [], endpoints: [], observed_at: 'bad-time' })));
  renderTab();
  expect(await screen.findByText('Không có workloads')).toBeVisible();
  expect(screen.getByText('Không có endpoints')).toBeVisible();
  expect(screen.getByText('Chưa có thời điểm quan sát')).toBeVisible();
  expect(screen.queryByText('0/0 sẵn sàng')).not.toBeInTheDocument();
});

it('does not expose unsafe endpoint or telemetry URLs as clickable links', async () => {
  vi.stubGlobal('fetch', vi.fn(async (url: string) => json(url === '/api/v1/targets' ? [summary] : {
    ...context, endpoints: [{ ...context.endpoints[0], url: 'javascript:alert(1)' }],
    telemetry_source: { ...context.telemetry_source, prometheus_url: 'data:text/html,unsafe', loki_url: '//logs.example/' },
  })));
  renderTab();
  expect(await screen.findByText('gateway', { selector: 'td' })).toBeVisible();
  expect(screen.queryByRole('link', { name: 'gateway' })).not.toBeInTheDocument();
  expect(screen.queryByRole('link', { name: 'Prometheus' })).not.toBeInTheDocument();
  expect(screen.queryByRole('link', { name: 'Loki' })).not.toBeInTheDocument();
  expect(screen.getByRole('link', { name: 'Alertmanager' })).toHaveAttribute('href', 'http://alerts.example/');
});

it('retains data with a stale warning when a context refetch fails', async () => {
  renderTab();
  expect(await screen.findByText('1/2 sẵn sàng')).toBeVisible();
  vi.stubGlobal('fetch', vi.fn(async () => new Response('', { status: 503 })));
  await client.refetchQueries({ queryKey: ['target', summary.target_id], exact: true });
  expect(await screen.findByText('Chi tiết chưa được cập nhật')).toBeVisible();
  expect(screen.getByText('1/2 sẵn sàng')).toBeVisible();
  expect(screen.getByRole('button', { name: 'Thử lại' })).toBeVisible();
});

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { IntegrationCatalogEntry, IntegrationConnection } from '../../api/types';
import * as integrationsApi from '../../api/integrations';
import { MarketplacePage } from './MarketplacePage';

vi.mock('../../api/integrations', () => ({
  getIntegrationsAdminToken: vi.fn(() => ''),
  setIntegrationsAdminToken: vi.fn(),
  makeIntegrationIdempotencyKey: vi.fn().mockReturnValue('test-key'),
  fetchIntegrationCatalog: vi.fn(),
  listIntegrationHealth: vi.fn(),
  listIntegrationConnections: vi.fn(),
  listIntegrationBindings: vi.fn(),
  listIntegrationAuditEvents: vi.fn(),
  installIntegration: vi.fn(),
  createIntegrationConnection: vi.fn(),
  testIntegrationConnection: vi.fn(),
  setIntegrationBinding: vi.fn(),
}));

const catalogEntry: IntegrationCatalogEntry = {
  provider_id: 'prometheus',
  version: '1.0.0',
  display_name: 'Prometheus',
  protocol_version: '1',
  artifact_digest: 'sha256:abc',
  capabilities: ['metrics.query_range'],
  configuration_schema: {
    properties: {
      url: { type: 'string', title: 'Endpoint URL' },
      bearer_token: { type: 'string', title: 'Bearer token', description: 'Provider token' },
    },
  },
  secret_fields: ['bearer_token'],
};

function connection(overrides: Partial<IntegrationConnection> = {}): IntegrationConnection {
  return {
    connection_id: 'prometheus-prod',
    provider_id: 'prometheus',
    display_name: 'Prometheus production',
    enabled: true,
    status: 'HEALTHY',
    parameters: { url: 'https://prometheus.internal' },
    secrets: {
      bearer_token: { algorithm: 'AES-256-GCM', key_version: 'v2', ciphertext_bytes: 24 },
    },
    last_tested_at: '2026-09-06T10:00:00Z',
    created_at: '2026-09-01T00:00:00Z',
    updated_at: '2026-09-06T10:00:00Z',
    last_error_code: null,
    last_error_message: null,
    ...overrides,
  };
}

function renderPage() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter>
        <MarketplacePage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

async function findHealthTable() {
  const table = await screen.findByRole('table', { name: 'Trạng thái integrations' });
  await waitFor(() => {
    expect(within(table).queryByText(/đang tải trạng thái integrations/i)).not.toBeInTheDocument();
  });
  return table;
}

describe('MarketplacePage', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(integrationsApi.getIntegrationsAdminToken).mockReturnValue('admin-test-token');
    vi.mocked(integrationsApi.makeIntegrationIdempotencyKey).mockReturnValue('test-key');
    vi.mocked(integrationsApi.fetchIntegrationCatalog).mockResolvedValue({
      items: [catalogEntry],
      total: 1,
    });
    vi.mocked(integrationsApi.listIntegrationHealth).mockResolvedValue({
      status: 'degraded',
      queued_operations: 1,
      installed_providers: 0,
      enabled_connections: 0,
    });
    vi.mocked(integrationsApi.listIntegrationConnections).mockResolvedValue({ items: [], total: 0 });
    vi.mocked(integrationsApi.listIntegrationBindings).mockResolvedValue({ items: [], total: 0 });
    vi.mocked(integrationsApi.listIntegrationAuditEvents).mockResolvedValue({ items: [], total: 0 });
    vi.mocked(integrationsApi.installIntegration).mockRejectedValue(
      new Error('Provider bundle verification failed'),
    );
    vi.mocked(integrationsApi.createIntegrationConnection).mockResolvedValue(connection());
    vi.mocked(integrationsApi.testIntegrationConnection).mockResolvedValue({
      operation_id: 'op-test-1',
      operation_type: 'TEST_CONNECTION',
      status: 'QUEUED',
    });
    vi.mocked(integrationsApi.setIntegrationBinding).mockResolvedValue({
      capability: 'metrics.query_range',
      provider_id: 'prometheus',
      connection_id: 'prometheus-prod',
      active: true,
      updated_at: '2026-09-06T10:00:00Z',
    });
  });

  it('asks for an admin token without loading protected control-plane data', async () => {
    vi.mocked(integrationsApi.getIntegrationsAdminToken).mockReturnValue('');
    vi.mocked(integrationsApi.fetchIntegrationCatalog).mockRejectedValue(
      new Error('Missing or invalid Authorization header'),
    );

    renderPage();

    expect(await screen.findByText('Cần cấu hình token quản trị')).toBeInTheDocument();
    expect(screen.queryByText('Missing or invalid Authorization header')).not.toBeInTheDocument();
  });

  it('renders a health-first Integrations workspace without leaking secrets', async () => {
    vi.mocked(integrationsApi.listIntegrationConnections).mockResolvedValue({
      items: [
        connection({
          status: 'UNHEALTHY',
          last_error_code: 'auth_failed',
          last_error_message: 'token rejected',
          parameters: { url: 'https://prometheus.internal', bearer_token: 'raw-secret' },
        }),
      ],
      total: 1,
    });

    renderPage();

    expect(await screen.findByRole('heading', { name: 'Integrations' })).toBeInTheDocument();
    const table = await findHealthTable();
    expect(table).toBeInTheDocument();
    expect(within(table).getByText(/lỗi xác thực/i)).toBeInTheDocument();
    expect(screen.queryByDisplayValue('raw-secret')).not.toBeInTheDocument();
    expect(screen.queryByText('raw-secret')).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /cấu hình prometheus production/i }));

    expect(screen.queryByDisplayValue('raw-secret')).not.toBeInTheDocument();
    expect(screen.getByText('Đã cấu hình')).toBeInTheDocument();
    expect(screen.getByLabelText('Bearer token')).toHaveValue('');
    expect(screen.getByLabelText('Bearer token')).toHaveAttribute('type', 'password');
    expect(screen.getByLabelText('Token quản trị')).toHaveAttribute('type', 'password');
  });

  it('shows partial health, an empty connections table, and catalogue actions', async () => {
    renderPage();

    expect(await screen.findByRole('heading', { name: 'Integrations' })).toBeInTheDocument();
    expect(await findHealthTable()).toBeInTheDocument();
    expect(await screen.findByText('Suy giảm')).toBeInTheDocument();
    expect(screen.getByText(/chưa có connection/i)).toBeInTheDocument();
    expect(screen.getByText(/chưa có audit/i)).toBeInTheDocument();
    expect(screen.getAllByText('Prometheus').length).toBeGreaterThan(0);
    expect(screen.getByRole('button', { name: /install prometheus/i })).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'Integration marketplace' })).not.toBeInTheDocument();
    expect(screen.queryByText('No connections configured yet.')).not.toBeInTheDocument();
  });

  it('keeps an install failure visible to the operator', async () => {
    renderPage();

    fireEvent.click(await screen.findByRole('button', { name: /install prometheus/i }));
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('Provider bundle verification failed');
    expect(alert).toHaveTextContent(/không xác định được loại lỗi/i);
  });

  it('creates a connection from the configuration form without sending secrets', async () => {
    renderPage();
    await screen.findByRole('heading', { name: 'Integrations' });

    fireEvent.change(screen.getByLabelText('Mã connection'), { target: { value: 'prometheus-prod' } });
    fireEvent.change(screen.getByLabelText('Tên hiển thị'), { target: { value: 'Prometheus production' } });
    fireEvent.change(screen.getByLabelText('Endpoint URL'), { target: { value: 'https://prometheus.internal' } });
    fireEvent.change(screen.getByLabelText('Bearer token'), { target: { value: 'raw-secret' } });
    fireEvent.click(screen.getByRole('button', { name: /tạo connection/i }));

    await waitFor(() => {
      expect(integrationsApi.createIntegrationConnection).toHaveBeenCalledWith({
        connection_id: 'prometheus-prod',
        provider_id: 'prometheus',
        display_name: 'Prometheus production',
        parameters: { url: 'https://prometheus.internal' },
      });
    });
    expect(JSON.stringify(vi.mocked(integrationsApi.createIntegrationConnection).mock.calls[0][0])).not.toContain(
      'raw-secret',
    );
  });

  it('tests a connection and surfaces an accepted operation', async () => {
    vi.mocked(integrationsApi.listIntegrationConnections).mockResolvedValue({
      items: [connection()],
      total: 1,
    });

    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: /kiểm tra prometheus production/i }));

    await waitFor(() => {
      expect(integrationsApi.testIntegrationConnection).toHaveBeenCalledWith('prometheus-prod', 'test-key');
    });
    expect(await screen.findByRole('status', { name: /thao tác đã được chấp nhận/i })).toHaveTextContent('op-test-1');
  });

  it('binds an enabled connection to a capability', async () => {
    vi.mocked(integrationsApi.listIntegrationConnections).mockResolvedValue({
      items: [connection()],
      total: 1,
    });

    renderPage();
    await findHealthTable();
    const binder = screen.getByLabelText('Gán metrics.query_range');
    fireEvent.change(binder, { target: { value: 'prometheus-prod' } });

    await waitFor(() => {
      expect(integrationsApi.setIntegrationBinding).toHaveBeenCalledWith('metrics.query_range', 'prometheus-prod');
    });
  });

  it('renders disabled and unknown unhealthy states without guessing an error class', async () => {
    vi.mocked(integrationsApi.listIntegrationConnections).mockResolvedValue({
      items: [
        connection({
          connection_id: 'prometheus-disabled',
          display_name: 'Prometheus disabled',
          enabled: false,
          status: 'DISABLED',
        }),
        connection({
          connection_id: 'prometheus-unhealthy',
          display_name: 'Prometheus unhealthy',
          status: 'UNHEALTHY',
          last_error_code: null,
          last_error_message: 'unexpected provider reply',
        }),
      ],
      total: 2,
    });

    renderPage();
    const table = await findHealthTable();

    expect(within(table).getByText('Tắt')).toBeInTheDocument();
    expect(within(table).getByText('Không khỏe')).toBeInTheDocument();
    expect(within(table).getByText(/không xác định được loại lỗi/i)).toBeInTheDocument();
    expect(within(table).getByText(/unexpected provider reply/i)).toBeInTheDocument();
    expect(within(table).queryByText(/lỗi xác thực/i)).not.toBeInTheDocument();
    expect(within(table).queryByText(/lỗi cấu hình/i)).not.toBeInTheDocument();
  });

  it('classifies a control-plane authorization failure from a known admin-token response', async () => {
    vi.mocked(integrationsApi.listIntegrationHealth).mockRejectedValue(
      new Error('Invalid integrations admin token'),
    );

    renderPage();

    expect(await screen.findByText(/lỗi xác thực/i)).toBeInTheDocument();
    expect(screen.getByText(/invalid integrations admin token/i)).toBeInTheDocument();
  });

  it('keeps health status and configuration actions visible without hover', async () => {
    vi.mocked(integrationsApi.listIntegrationConnections).mockResolvedValue({
      items: [connection()],
      total: 1,
    });

    renderPage();

    const table = await findHealthTable();
    expect(within(table).getByText('Khỏe mạnh')).toBeVisible();
    const configure = screen.getByRole('button', { name: /cấu hình prometheus production/i });
    configure.focus();
    expect(configure).toHaveFocus();
    const install = screen.getByRole('button', { name: /install prometheus/i });
    install.focus();
    expect(install).toHaveFocus();
  });
});

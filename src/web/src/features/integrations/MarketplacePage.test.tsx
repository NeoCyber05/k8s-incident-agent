import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';
import { MarketplacePage } from './MarketplacePage';

vi.mock('../../api/integrations', () => ({
  getIntegrationsAdminToken: () => '',
  setIntegrationsAdminToken: vi.fn(),
  makeIntegrationIdempotencyKey: vi.fn().mockReturnValue('test-key'),
  fetchIntegrationCatalog: vi.fn().mockResolvedValue({
    items: [
      {
        provider_id: 'prometheus',
        version: '1.0.0',
        display_name: 'Prometheus',
        protocol_version: '1',
        artifact_digest: 'sha256:abc',
        capabilities: ['metrics.query_range'],
        configuration_schema: { properties: { url: { type: 'string', title: 'Endpoint URL' } } },
        secret_fields: [],
      },
    ],
    total: 1,
  }),
  listIntegrationHealth: vi.fn().mockResolvedValue({
    status: 'degraded',
    queued_operations: 1,
    installed_providers: 0,
    enabled_connections: 0,
  }),
  listIntegrationConnections: vi.fn().mockResolvedValue({ items: [], total: 0 }),
  listIntegrationBindings: vi.fn().mockResolvedValue({ items: [], total: 0 }),
  listIntegrationAuditEvents: vi.fn().mockResolvedValue({ items: [], total: 0 }),
  installIntegration: vi.fn().mockRejectedValue(new Error('Provider bundle verification failed')),
  createIntegrationConnection: vi.fn(),
  testIntegrationConnection: vi.fn(),
}));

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

describe('MarketplacePage', () => {
  it('shows partial health, an empty connections state, and catalogue actions', async () => {
    renderPage();

    expect(await screen.findByRole('heading', { name: 'Integration marketplace' })).toBeInTheDocument();
    await screen.findByRole('heading', { name: 'Prometheus' });
    await waitFor(() => expect(screen.getAllByText('Degraded').length).toBeGreaterThan(0));
    expect(screen.getByText('No connections configured yet.')).toBeInTheDocument();
    expect(screen.getAllByText('Prometheus').length).toBeGreaterThan(0);
    expect(screen.getByRole('button', { name: /install prometheus/i })).toBeInTheDocument();
  });

  it('keeps an install failure visible to the operator', async () => {
    renderPage();

    fireEvent.click(await screen.findByRole('button', { name: /install prometheus/i }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Provider bundle verification failed');
  });
});

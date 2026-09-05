import { beforeEach, describe, expect, it, vi } from 'vitest';
import {
  fetchIntegrationCatalog,
  installIntegration,
  listIntegrationHealth,
} from './integrations';

describe('integration API client', () => {
  beforeEach(() => {
    localStorage.clear();
    vi.restoreAllMocks();
  });

  it('uses the admin token and preserves the catalogue envelope', async () => {
    localStorage.setItem('integrations_admin_token', 'admin-test-token');
    const response = { items: [], total: 0 };
    const fetchMock = vi.fn().mockResolvedValue({ ok: true, json: async () => response });
    vi.stubGlobal('fetch', fetchMock);

    await expect(fetchIntegrationCatalog()).resolves.toEqual(response);

    expect(fetchMock).toHaveBeenCalledWith('/api/v1/integrations/catalog', {
      headers: { Authorization: 'Bearer admin-test-token' },
    });
  });

  it('uses 202 mutation endpoints with an idempotency key', async () => {
    const accepted = { operation_id: 'op-1', operation_type: 'INSTALL', status: 'QUEUED' };
    const fetchMock = vi.fn().mockResolvedValue({ ok: true, status: 202, json: async () => accepted });
    vi.stubGlobal('fetch', fetchMock);

    await expect(installIntegration('prometheus', '1.0.0', 'install-prometheus-1')).resolves.toEqual(accepted);

    expect(fetchMock).toHaveBeenCalledWith('/api/v1/integrations/installations/prometheus/install', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ version: '1.0.0', idempotency_key: 'install-prometheus-1' }),
    });
  });

  it('normalizes health as a typed response without hiding partial state', async () => {
    const health = { status: 'degraded', queued_operations: 1, installed_providers: 2, enabled_connections: 1 };
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, json: async () => health }));

    await expect(listIntegrationHealth()).resolves.toMatchObject({ status: 'degraded', queued_operations: 1 });
  });
});

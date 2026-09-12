import { afterEach, describe, expect, it, vi } from 'vitest';
import { setIntegrationsAdminToken } from '../../api/integrations';
import { approveAction, getAction, rejectAction } from './actionsApi';

const RECORD = {
  id: 'a-1',
  action_name: 'scale_workload',
  action_version: '1',
  state: 'awaiting_approval',
  fingerprint: 'abc123',
  target_summary: 'Deployment/api in payments',
  cluster: 'primary',
  namespace: 'payments',
  resource_kind: 'Deployment',
  resource_name: 'api',
  arguments: { replicas: 3 },
  risk: 'medium',
  reason: 'restore capacity',
  expected_impact: 'increase replicas',
  blast_radius: 'payments/api',
  planned_verification: 'ready replicas == 3',
  rollback_guidance: 'scale back',
  failure_code: null,
};

describe('actionsApi', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    localStorage.clear();
  });

  it('sends the operator token and fingerprint on approve', async () => {
    setIntegrationsAdminToken('op-token');
    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({ ...RECORD, state: 'approved' }), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    }));
    vi.stubGlobal('fetch', fetchMock);

    await approveAction('a-1', 'abc123', 'Khôi phục dịch vụ đã xác nhận lỗi');

    expect(fetchMock).toHaveBeenCalledWith('/api/v1/actions/a-1/approve', expect.objectContaining({
      method: 'POST',
      headers: expect.objectContaining({ Authorization: 'Bearer op-token' }),
      body: JSON.stringify({ fingerprint: 'abc123', reason: 'Khôi phục dịch vụ đã xác nhận lỗi' }),
    }));
  });

  it('loads a durable action by id', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify(RECORD), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    })));
    await expect(getAction('a-1')).resolves.toMatchObject({ id: 'a-1', fingerprint: 'abc123' });
  });

  it('rejects with the displayed fingerprint', async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({ ...RECORD, state: 'rejected' }), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    }));
    vi.stubGlobal('fetch', fetchMock);
    await rejectAction('a-1', 'abc123', 'Không đủ bằng chứng');
    expect(fetchMock).toHaveBeenCalledWith('/api/v1/actions/a-1/reject', expect.objectContaining({
      method: 'POST',
      body: JSON.stringify({ fingerprint: 'abc123', reason: 'Không đủ bằng chứng' }),
    }));
  });
});

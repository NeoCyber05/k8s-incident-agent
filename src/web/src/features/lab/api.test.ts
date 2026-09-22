import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fetchLabReadiness } from './api';

describe('lab API client', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it('loads runtime and Kubernetes readiness from the lab boundary', async () => {
    const payload = {
      ready: false,
      runtime: true,
      kubernetes: false,
      code: 'KUBERNETES_UNAVAILABLE',
    };
    const fetchMock = vi.fn().mockResolvedValue({ ok: true, json: async () => payload });
    vi.stubGlobal('fetch', fetchMock);

    await expect(fetchLabReadiness()).resolves.toEqual(payload);
    expect(fetchMock).toHaveBeenCalledWith('/api/v1/lab/readiness');
  });
});

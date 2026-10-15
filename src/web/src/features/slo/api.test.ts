import { afterEach, expect, it, vi } from 'vitest';
import { fetchSloOverview } from './api';

afterEach(() => { vi.unstubAllGlobals(); });

it('loads the overview from the SLO endpoint with cancellation support', async () => {
  const overview = { evaluated_at: '2026-10-13T00:00:00Z', items: [] };
  const fetcher = vi.fn().mockResolvedValue(new Response(JSON.stringify(overview)));
  vi.stubGlobal('fetch', fetcher);
  const signal = new AbortController().signal;
  expect(await fetchSloOverview({ signal })).toEqual(overview);
  expect(fetcher).toHaveBeenCalledWith('/api/v1/slo', { signal });
});

it('rejects HTTP failures instead of returning fixture observations', async () => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('', { status: 503 })));
  await expect(fetchSloOverview()).rejects.toThrow('Không tải được SLO (HTTP 503)');
});

it('propagates transport failures', async () => {
  vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('offline')));
  await expect(fetchSloOverview()).rejects.toThrow('offline');
});

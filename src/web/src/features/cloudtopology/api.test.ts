import { afterEach, expect, it, vi } from 'vitest';
import { fetchCloudTopology } from './api';

afterEach(() => { vi.unstubAllGlobals(); });
it('encodes full scope and passes abort signal', async () => {
  const fetchMock=vi.fn().mockResolvedValue({ok:true,json:async()=>({})}); vi.stubGlobal('fetch',fetchMock);
  const signal=new AbortController().signal;
  await fetchCloudTopology({application_id:'app',environment:'dev',namespace:'ns one',source_id:'source'},'5m','api/a',3,signal);
  const [url,options]=fetchMock.mock.calls[0];
  expect(new URL(url,'http://test').searchParams.get('namespace')).toBe('ns one');
  expect(new URL(url,'http://test').searchParams.get('service')).toBe('api/a');
  expect(options.signal).toBe(signal);
});

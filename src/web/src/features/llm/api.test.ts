import { afterEach, describe, expect, it, vi } from 'vitest';
import { fetchChatModelOptions, fetchConnections, updateSessionModel } from './api';

describe('LLM API contracts', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    localStorage.clear();
  });

  it('loads chat options without requiring an admin token', async () => {
    const fetchMock = vi.fn().mockResolvedValue({ ok: true, json: async () => ({ items: [], assistant_default: null }) });
    vi.stubGlobal('fetch', fetchMock);
    await fetchChatModelOptions();
    expect(fetchMock).toHaveBeenCalledWith('/api/v1/chat/model-options', expect.objectContaining({
      headers: { Accept: 'application/json' },
    }));
  });

  it('sends a session choice without credentials or admin authorization', async () => {
    const fetchMock = vi.fn().mockResolvedValue({ ok: true, json: async () => ({ id: 's1', llm_selection_revision: 1 }) });
    vi.stubGlobal('fetch', fetchMock);
    await updateSessionModel('s1', { connection_id: 'c1', model: 'chat-a' }, 0);
    const init = fetchMock.mock.calls[0][1] as RequestInit;
    expect(JSON.parse(String(init.body))).toEqual({ selection: { connection_id: 'c1', model: 'chat-a' }, expected_revision: 0 });
    expect(init.headers).toEqual({ 'Content-Type': 'application/json', Accept: 'application/json' });
    expect(JSON.stringify(init.body)).not.toContain('api_key');
  });

  it('manages providers without sending a stored integrations administration token', async () => {
    localStorage.setItem('integrations_admin_token', 'admin-token');
    const fetchMock = vi.fn().mockResolvedValue({ ok: true, json: async () => ({ items: [] }) });
    vi.stubGlobal('fetch', fetchMock);
    await fetchConnections();
    expect(fetchMock.mock.calls[0][1].headers).not.toHaveProperty('Authorization');
  });

  it('surfaces a model selection conflict from the server', async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: false, status: 409, statusText: 'Conflict', json: async () => ({ detail: 'Model selection changed' }),
    });
    vi.stubGlobal('fetch', fetchMock);
    await expect(updateSessionModel('s1', null, 0)).rejects.toThrow('Model selection changed');
  });
});

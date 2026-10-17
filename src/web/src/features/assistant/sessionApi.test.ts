import { describe, expect, it, vi, beforeEach } from 'vitest';
import {
  SessionApiError,
  activateSession,
  archiveSession,
  createSession,
  fetchSession,
  fetchSessionEvents,
  fetchSessions,
  streamSession,
  updateSessionScope,
} from './sessionApi';

describe('sessionApi', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it('streams a message without browser-owned history or target context', async () => {
    const mockReader = {
      read: vi
        .fn()
        .mockResolvedValueOnce({
          value: new TextEncoder().encode(
            'event: run_started\ndata: {"session_id":"s1","run_id":"r1","payload":{"session_id":"s1","run_id":"r1"}}\n\n',
          ),
          done: false,
        })
        .mockResolvedValueOnce({ value: undefined, done: true }),
      releaseLock: vi.fn(),
    };

    const mockFetch = vi.fn().mockResolvedValue({
      ok: true,
      body: { getReader: () => mockReader },
    });
    vi.stubGlobal('fetch', mockFetch);

    const onEvent = vi.fn();
    await streamSession('session-1', 'Kiểm tra lỗi', { onEvent });

    expect(mockFetch).toHaveBeenCalledWith(
      '/api/v1/chat/sessions/session-1/runs/stream',
      expect.objectContaining({
        method: 'POST',
        headers: { Accept: 'text/event-stream', 'Content-Type': 'application/json' },
        body: JSON.stringify({ message: 'Kiểm tra lỗi' }),
      }),
    );
    expect(onEvent).toHaveBeenCalledWith(
      expect.objectContaining({ type: 'run_started', payload: { session_id: 's1', run_id: 'r1' } }),
    );
  });

  it('throws typed SessionApiError on HTTP 409 conflict', async () => {
    const mockFetch = vi.fn().mockResolvedValue({
      ok: false,
      status: 409,
      json: async () => ({
        code: 'SESSION_BUSY',
        active_run_id: 'run-99',
        message: 'Session is currently busy',
      }),
    });
    vi.stubGlobal('fetch', mockFetch);

    const onEvent = vi.fn();
    await expect(streamSession('session-1', 'chạy tiếp', { onEvent })).rejects.toThrow(SessionApiError);
    try {
      await streamSession('session-1', 'chạy tiếp', { onEvent });
    } catch (err) {
      expect(err).toBeInstanceOf(SessionApiError);
      const apiErr = err as SessionApiError;
      expect(apiErr.code).toBe('SESSION_BUSY');
      expect(apiErr.active_run_id).toBe('run-99');
    }
  });

  it('calls createSession with correct scope body', async () => {
    const mockFetch = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({ id: 's-new', kind: 'ADHOC', status: 'ACTIVE' }),
    });
    vi.stubGlobal('fetch', mockFetch);

    const res = await createSession({ type: 'SYSTEM' });
    expect(mockFetch).toHaveBeenCalledWith('/api/v1/chat/sessions', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ scope: { type: 'SYSTEM' } }),
    });
    expect(res.id).toBe('s-new');
  });

  it('calls fetchSessions with search params', async () => {
    const mockFetch = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({ items: [], next_cursor: null }),
    });
    vi.stubGlobal('fetch', mockFetch);

    await fetchSessions({ limit: 10, include_archived: true, cursor: 'cur1' });
    expect(mockFetch).toHaveBeenCalledWith(
      expect.stringContaining('/api/v1/chat/sessions?'),
      expect.anything(),
    );
    const url = mockFetch.mock.calls[0][0] as string;
    expect(url).toContain('limit=10');
    expect(url).toContain('include_archived=true');
    expect(url).toContain('cursor=cur1');
  });

  it('calls fetchSessionEvents with after_sequence param', async () => {
    const mockFetch = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => [],
    });
    vi.stubGlobal('fetch', mockFetch);

    await fetchSessionEvents('session-1', 5);
    expect(mockFetch).toHaveBeenCalledWith(
      '/api/v1/chat/sessions/session-1/events?after_sequence=5&limit=100',
      expect.anything(),
    );
  });

  it('loads proactive updates and approval transitions after the first 100 events', async () => {
    const history = Array.from({ length: 100 }, (_, index) => ({
      id: `event-${index + 1}`, session_id: 'session-1', sequence: index + 1,
      type: 'agent_message', payload: { content: `Message ${index + 1}` },
      actor_source: 'AGENT', actor_id: 'rca', created_at: '',
    }));
    const update = { ...history[0], id: 'event-101', sequence: 101,
      type: 'action_proposed', payload: { action_id: 'a-1', state: 'approved' } };
    const mockFetch = vi.fn()
      .mockResolvedValueOnce({ ok: true, json: async () => history })
      .mockResolvedValueOnce({ ok: true, json: async () => [update] });
    vi.stubGlobal('fetch', mockFetch);

    expect(await fetchSessionEvents('session-1')).toEqual([...history, update]);
    expect(mockFetch).toHaveBeenNthCalledWith(2,
      '/api/v1/chat/sessions/session-1/events?after_sequence=100&limit=100', expect.anything());
  });

  it('calls updateSessionScope, archiveSession, and activateSession', async () => {
    const mockFetch = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({ id: 's1' }),
    });
    vi.stubGlobal('fetch', mockFetch);

    await updateSessionScope('s1', { type: 'TARGET', target_id: 'hotel-reservation' });
    expect(mockFetch).toHaveBeenCalledWith('/api/v1/chat/sessions/s1/scope', {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ scope: { type: 'TARGET', target_id: 'hotel-reservation' } }),
    });

    await archiveSession('s1');
    expect(mockFetch).toHaveBeenCalledWith('/api/v1/chat/sessions/s1/archive', {
      method: 'POST',
    });

    await activateSession('s1');
    expect(mockFetch).toHaveBeenCalledWith('/api/v1/chat/sessions/s1/activate', {
      method: 'POST',
    });

    await fetchSession('s1');
    expect(mockFetch).toHaveBeenCalledWith('/api/v1/chat/sessions/s1', {
      headers: { Accept: 'application/json' },
    });
  });
});

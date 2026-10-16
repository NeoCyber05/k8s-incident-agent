import { parseFrame } from './api';
import type {
  ChatSessionSummary,
  SessionEventItem,
  SessionListResponse,
  SessionScope,
} from './sessionTypes';
import type { StreamCallbacks } from './types';
import type { LlmSelection } from '../llm/types';

export class SessionApiError extends Error {
  code: string;
  active_run_id?: string;
  audit_url?: string;

  constructor(message: string, code: string, active_run_id?: string, audit_url?: string) {
    super(message);
    this.name = 'SessionApiError';
    this.code = code;
    this.active_run_id = active_run_id;
    this.audit_url = audit_url;
  }
}

export async function createSession(scope: SessionScope, llmSelection?: LlmSelection | null): Promise<ChatSessionSummary> {
  const response = await fetch('/api/v1/chat/sessions', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ scope, ...(llmSelection !== undefined ? { llm_selection: llmSelection } : {}) }),
  });
  if (!response.ok) {
    const errorText = await response.text();
    throw new Error(`Failed to create session: ${response.status} ${errorText}`);
  }
  return response.json() as Promise<ChatSessionSummary>;
}

export async function fetchSessions(params?: {
  cursor?: string | null;
  limit?: number;
  include_archived?: boolean;
  kind?: string;
  scope_type?: string;
}): Promise<SessionListResponse> {
  const search = new URLSearchParams();
  if (params?.cursor) search.set('cursor', params.cursor);
  if (params?.limit) search.set('limit', String(params.limit));
  if (params?.include_archived) search.set('include_archived', 'true');
  if (params?.kind) search.set('kind', params.kind);
  if (params?.scope_type) search.set('scope_type', params.scope_type);

  const query = search.toString();
  const url = query ? `/api/v1/chat/sessions?${query}` : '/api/v1/chat/sessions';
  const response = await fetch(url, { headers: { Accept: 'application/json' } });
  if (!response.ok) {
    throw new Error(`Failed to fetch sessions: ${response.status}`);
  }
  return response.json() as Promise<SessionListResponse>;
}

export async function fetchSession(sessionId: string): Promise<ChatSessionSummary> {
  const response = await fetch(`/api/v1/chat/sessions/${sessionId}`, {
    headers: { Accept: 'application/json' },
  });
  if (!response.ok) {
    throw new Error(`Failed to fetch session ${sessionId}: ${response.status}`);
  }
  return response.json() as Promise<ChatSessionSummary>;
}

export async function fetchSessionEvents(
  sessionId: string,
  afterSequence: number = 0,
): Promise<SessionEventItem[]> {
  const events: SessionEventItem[] = [];
  const pageSize = 100;
  let cursor = afterSequence;
  while (true) {
    const response = await fetch(
      `/api/v1/chat/sessions/${sessionId}/events?after_sequence=${cursor}&limit=${pageSize}`,
      { headers: { Accept: 'application/json' } },
    );
    if (!response.ok) {
      throw new Error(`Failed to fetch events for session ${sessionId}: ${response.status}`);
    }
    const page = await response.json() as SessionEventItem[];
    events.push(...page);
    if (page.length < pageSize) return events;
    const nextCursor = Math.max(...page.map((event) => event.sequence));
    if (nextCursor <= cursor) throw new Error(`Session event cursor did not advance for ${sessionId}`);
    cursor = nextCursor;
  }
}

export async function updateSessionScope(
  sessionId: string,
  scope: SessionScope,
): Promise<ChatSessionSummary> {
  const response = await fetch(`/api/v1/chat/sessions/${sessionId}/scope`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ scope }),
  });
  if (!response.ok) {
    throw new Error(`Failed to update scope for session ${sessionId}: ${response.status}`);
  }
  return response.json() as Promise<ChatSessionSummary>;
}

export async function archiveSession(sessionId: string): Promise<ChatSessionSummary> {
  const response = await fetch(`/api/v1/chat/sessions/${sessionId}/archive`, {
    method: 'POST',
  });
  if (!response.ok) {
    throw new Error(`Failed to archive session ${sessionId}: ${response.status}`);
  }
  return response.json() as Promise<ChatSessionSummary>;
}

export async function activateSession(sessionId: string): Promise<ChatSessionSummary> {
  const response = await fetch(`/api/v1/chat/sessions/${sessionId}/activate`, {
    method: 'POST',
  });
  if (!response.ok) {
    throw new Error(`Failed to activate session ${sessionId}: ${response.status}`);
  }
  return response.json() as Promise<ChatSessionSummary>;
}

export async function streamSession(
  sessionId: string,
  message: string,
  callbacks: StreamCallbacks,
  signal?: AbortSignal,
): Promise<void> {
  const response = await fetch(`/api/v1/chat/sessions/${sessionId}/runs/stream`, {
    method: 'POST',
    headers: { Accept: 'text/event-stream', 'Content-Type': 'application/json' },
    body: JSON.stringify({ message }),
    signal,
  });

  if (!response.ok || !response.body) {
    let code = 'UNKNOWN_ERROR';
    let detail = `Session run failed (${response.status})`;
    let activeRunId: string | undefined;
    let auditUrl: string | undefined;

    try {
      const body = (await response.json()) as {
        code?: string;
        detail?: string;
        message?: string;
        active_run_id?: string;
        audit_url?: string;
      };
      if (body.code) code = body.code;
      if (body.detail || body.message) detail = body.detail || body.message || detail;
      if (body.active_run_id) activeRunId = body.active_run_id;
      if (body.audit_url) auditUrl = body.audit_url;
    } catch {
      // Fallback to HTTP status text
    }

    if (response.status === 409) {
      throw new SessionApiError(detail, code, activeRunId, auditUrl);
    }
    throw new Error(detail);
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';

  const dispatch = (frame: string) => {
    if (!frame.trim()) return;
    try {
      const event = parseFrame(frame);
      if (event) callbacks.onEvent(event);
    } catch (error) {
      const protocolError = error instanceof Error ? error : new Error('Invalid chat stream event');
      callbacks.onError?.(protocolError);
      throw protocolError;
    }
  };

  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let separator = buffer.search(/\r?\n\r?\n/);
      while (separator >= 0) {
        const frame = buffer.slice(0, separator);
        const separatorMatch = buffer.slice(separator).match(/^\r?\n\r?\n/);
        buffer = buffer.slice(separator + (separatorMatch?.[0].length ?? 2));
        dispatch(frame);
        separator = buffer.search(/\r?\n\r?\n/);
      }
    }
    buffer += decoder.decode();
    dispatch(buffer);
  } finally {
    reader.releaseLock();
  }
}

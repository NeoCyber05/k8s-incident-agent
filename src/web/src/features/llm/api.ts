import type {
  ChatModelOptions, LlmBinding, LlmBindingPurpose, LlmConnection, LlmConnectionDraft,
  LlmSelection, LlmUsageConsumer,
} from './types';

const API_BASE = '/api/v1/llm';

export type { LlmProviderKind } from './types';
import type { LlmProviderKind } from './types';

export interface LlmSettings {
  source: 'database' | 'environment';
  provider: LlmProviderKind;
  base_url: string | null;
  model: string;
  timeout_seconds: number;
  api_key_configured: boolean;
  api_key_hint: string | null;
  revision: number;
  updated_at: string | null;
  environment_model: string;
  gateway_base_url: string;
}

export interface LlmSettingsUpdate {
  provider: LlmProviderKind;
  base_url: string | null;
  model: string;
  timeout_seconds: number;
  /** Omit to keep the saved key. */
  api_key?: string;
  clear_api_key?: boolean;
}

export interface LlmModelInfo {
  id: string;
  name: string;
  vendor: string | null;
  kind: 'chat' | 'embedding';
}

export interface LlmCatalog {
  gateway_base_url: string;
  models: LlmModelInfo[];
  gemini_models: LlmModelInfo[];
}

export interface LlmTestResult {
  ok: boolean;
  model: string;
  latency_ms: number;
  reply: string | null;
  error: string | null;
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const response = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers: {
      ...(init.body ? { 'Content-Type': 'application/json' } : {}),
    },
  });
  if (!response.ok) {
    let message = `${response.status} ${response.statusText}`;
    try {
      const body = await response.json() as { detail?: unknown };
      if (typeof body.detail === 'string') message = body.detail;
      else if (Array.isArray(body.detail) && body.detail[0]?.msg) message = String(body.detail[0].msg);
    } catch {
      // Keep the HTTP status when the server did not return JSON.
    }
    throw new Error(message);
  }
  return response.json() as Promise<T>;
}

export const fetchLlmCatalog = () => request<LlmCatalog>('/catalog');
export const fetchLlmSettings = () => request<LlmSettings>('/settings');
export const saveLlmSettings = (body: LlmSettingsUpdate) =>
  request<LlmSettings>('/settings', { method: 'PUT', body: JSON.stringify(body) });
export const resetLlmSettings = () => request<LlmSettings>('/settings', { method: 'DELETE' });
export const testLlmSettings = (body: LlmSettingsUpdate) =>
  request<LlmTestResult>('/test', { method: 'POST', body: JSON.stringify(body) });
export const listLlmModels = (body: LlmSettingsUpdate) =>
  request<{ items: LlmModelInfo[]; total: number }>('/models', { method: 'POST', body: JSON.stringify(body) });

export interface LlmConnectionMutation extends Omit<LlmConnectionDraft, 'api_key' | 'clear_api_key'> {
  api_key?: string;
  clear_api_key?: boolean;
}

export const fetchConnections = async () => (await request<{ items: LlmConnection[] }>('/connections')).items;
export const createConnection = (body: LlmConnectionMutation) =>
  request<LlmConnection>('/connections', { method: 'POST', body: JSON.stringify(body) });
export const updateConnection = (id: string, expectedRevision: number, body: Partial<Omit<LlmConnectionMutation, 'provider'>> & { enabled?: boolean }) =>
  request<LlmConnection>(`/connections/${encodeURIComponent(id)}`, {
    method: 'PATCH', body: JSON.stringify({ ...body, expected_revision: expectedRevision }),
  });
type LlmDraftPayload = Omit<LlmConnectionMutation, 'name'>;
export const testConnectionDraft = (draft: LlmDraftPayload, connectionId?: string, expectedRevision?: number) =>
  request<LlmTestResult>('/connections/test-draft', {
    method: 'POST', body: JSON.stringify({ draft, ...(connectionId ? { connection_id: connectionId } : {}), ...(expectedRevision ? { expected_revision: expectedRevision } : {}) }),
  });
export const testSavedConnection = (id: string, expectedRevision: number, model?: string) =>
  request<LlmTestResult>(`/connections/${encodeURIComponent(id)}/test`, {
    method: 'POST', body: JSON.stringify({ expected_revision: expectedRevision, ...(model ? { model } : {}) }),
  });
export const refreshConnectionModels = (id: string) =>
  request<{ items: LlmModelInfo[]; total: number }>(`/connections/${encodeURIComponent(id)}/models`, { method: 'POST' });
export const listDraftModels = (draft: LlmDraftPayload, connectionId?: string, expectedRevision?: number) =>
  request<{ items: LlmModelInfo[]; total: number }>('/connections/models-draft', {
    method: 'POST', body: JSON.stringify({ draft, ...(connectionId ? { connection_id: connectionId } : {}), ...(expectedRevision ? { expected_revision: expectedRevision } : {}) }),
  });
export const fetchBindings = async () => (await request<{ items: LlmBinding[] }>('/bindings')).items;
export const updateBinding = (purpose: LlmBindingPurpose, selection: LlmSelection | null, expectedRevision: number) =>
  request<LlmBinding>(`/bindings/${purpose}`, {
    method: 'PUT', body: JSON.stringify({ selection, expected_revision: expectedRevision }),
  });
export const fetchLlmUsage = () => request<{ bindings: LlmBinding[]; consumers: LlmUsageConsumer[] }>('/usage');

async function runtimeRequest<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, {
    ...init,
    headers: { ...(init?.body ? { 'Content-Type': 'application/json' } : {}), Accept: 'application/json', ...init?.headers },
  });
  if (!response.ok) {
    let detail = `${response.status} ${response.statusText}`;
    try {
      const body = await response.json() as { detail?: string; code?: string };
      detail = body.detail || body.code || detail;
    } catch { /* Keep HTTP status. */ }
    throw new Error(detail);
  }
  return response.json() as Promise<T>;
}

export const fetchChatModelOptions = () => runtimeRequest<ChatModelOptions>('/api/v1/chat/model-options');
export const updateSessionModel = (sessionId: string, selection: LlmSelection | null, expectedRevision: number) =>
  runtimeRequest<{ id: string; llm_selection: LlmSelection | null; llm_selection_revision: number }>(
    `/api/v1/chat/sessions/${encodeURIComponent(sessionId)}/model`,
    { method: 'PATCH', body: JSON.stringify({ selection, expected_revision: expectedRevision }) },
  );

export type { ChatModelOptions, LlmConnection, LlmExecutionSnapshot, LlmSelection } from './types';

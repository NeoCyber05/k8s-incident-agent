import { getIntegrationsAdminToken } from '../../api/integrations';

const API_BASE = '/api/v1/llm';

export type LlmProviderKind = 'openai_compatible' | 'litellm';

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
}

export interface LlmTestResult {
  ok: boolean;
  model: string;
  latency_ms: number;
  reply: string | null;
  error: string | null;
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const token = getIntegrationsAdminToken();
  const response = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers: {
      ...(init.body ? { 'Content-Type': 'application/json' } : {}),
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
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

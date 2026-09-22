import {
  IntegrationAuditEvent,
  IntegrationBinding,
  IntegrationCatalogResponse,
  IntegrationCollection,
  IntegrationConnection,
  IntegrationConnectionRequest,
  IntegrationConnectionUpdateRequest,
  IntegrationHealth,
  IntegrationOperation,
  IntegrationOperationAccepted,
  IntegrationOperationType,
  ProviderCapability,
} from './types';

const API_BASE = '/api/v1/integrations';
const ADMIN_TOKEN_KEY = 'integrations_admin_token';

export function setIntegrationsAdminToken(token: string): void {
  if (token.trim()) localStorage.setItem(ADMIN_TOKEN_KEY, token.trim());
  else localStorage.removeItem(ADMIN_TOKEN_KEY);
}

export function getIntegrationsAdminToken(): string {
  return localStorage.getItem(ADMIN_TOKEN_KEY) ?? '';
}

function headers(json = false): HeadersInit {
  const token = getIntegrationsAdminToken();
  return {
    ...(json ? { 'Content-Type': 'application/json' } : {}),
    ...(token ? { Authorization: `Bearer ${token}` } : {}),
  };
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const response = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers: { ...headers(Boolean(init.body)), ...(init.headers ?? {}) },
  });
  if (!response.ok) {
    let message = `${response.status} ${response.statusText}`;
    try {
      const detail = await response.json() as { detail?: string | { message?: string } };
      if (typeof detail.detail === 'string') message = detail.detail;
      else if (detail.detail?.message) message = detail.detail.message;
    } catch {
      // Keep the HTTP status when the server did not return JSON.
    }
    throw new Error(message);
  }
  if (response.status === 204) return undefined as T;
  return response.json() as Promise<T>;
}

export function makeIntegrationIdempotencyKey(prefix: string): string {
  const random = typeof crypto !== 'undefined' && 'randomUUID' in crypto
    ? crypto.randomUUID()
    : `${Date.now()}-${Math.random().toString(16).slice(2)}`;
  return `${prefix}-${random}`;
}

export const fetchIntegrationCatalog = () =>
  request<IntegrationCatalogResponse>('/catalog');

const installationMutation = (
  providerId: string,
  action: 'install' | 'upgrade' | 'rollback',
  version: string,
  idempotencyKey: string,
) => request<IntegrationOperationAccepted>(`/installations/${encodeURIComponent(providerId)}/${action}`, {
  method: 'POST',
  body: JSON.stringify({ version, idempotency_key: idempotencyKey }),
});

export const installIntegration = (providerId: string, version: string, idempotencyKey: string) =>
  installationMutation(providerId, 'install', version, idempotencyKey);
export const upgradeIntegration = (providerId: string, version: string, idempotencyKey: string) =>
  installationMutation(providerId, 'upgrade', version, idempotencyKey);
export const rollbackIntegration = (providerId: string, version: string, idempotencyKey: string) =>
  installationMutation(providerId, 'rollback', version, idempotencyKey);

export const disableIntegration = (providerId: string, idempotencyKey: string) =>
  request<IntegrationOperationAccepted>(`/installations/${encodeURIComponent(providerId)}/disable`, {
    method: 'POST',
    body: JSON.stringify({ idempotency_key: idempotencyKey }),
  });

export const listIntegrationConnections = () =>
  request<IntegrationCollection<IntegrationConnection>>('/connections');

export const createIntegrationConnection = (body: IntegrationConnectionRequest) =>
  request<IntegrationConnection>('/connections', { method: 'POST', body: JSON.stringify(body) });

export const updateIntegrationConnection = (connectionId: string, body: IntegrationConnectionUpdateRequest) =>
  request<IntegrationConnection>(`/connections/${encodeURIComponent(connectionId)}`, {
    method: 'PUT',
    body: JSON.stringify(body),
  });

export const deleteIntegrationConnection = (connectionId: string) =>
  request<void>(`/connections/${encodeURIComponent(connectionId)}`, { method: 'DELETE' });

export const testIntegrationConnection = (connectionId: string, idempotencyKey: string) =>
  request<IntegrationOperationAccepted>(`/connections/${encodeURIComponent(connectionId)}/test`, {
    method: 'POST',
    body: JSON.stringify({ idempotency_key: idempotencyKey }),
  });

export const listIntegrationBindings = () =>
  request<IntegrationCollection<IntegrationBinding>>('/bindings');

export const setIntegrationBinding = (capability: ProviderCapability, connectionId: string) =>
  request<IntegrationBinding>(`/bindings/${encodeURIComponent(capability)}`, {
    method: 'PUT',
    body: JSON.stringify({ connection_id: connectionId }),
  });

export const fetchIntegrationOperation = (operationId: string) =>
  request<IntegrationOperation>(`/operations/${encodeURIComponent(operationId)}`);

export const listIntegrationHealth = () => request<IntegrationHealth>('/health');

export const listIntegrationAuditEvents = (limit = 100) =>
  request<IntegrationCollection<IntegrationAuditEvent>>(`/audit-events?limit=${limit}`);

export function operationTypeLabel(type: IntegrationOperationType): string {
  return type.replace(/_/g, ' ').toLowerCase();
}

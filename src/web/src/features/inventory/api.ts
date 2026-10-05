import type { ImportResult, InventoryKind, WriteResult } from './types';

const API_BASE = '/api/v1/its/inventory';
const TOKEN_KEY = 'its_inventory_admin_token';

export function getInventoryToken(): string {
  try {
    return localStorage.getItem(TOKEN_KEY) ?? '';
  } catch {
    return '';
  }
}

export function setInventoryToken(token: string): void {
  try {
    if (token.trim()) localStorage.setItem(TOKEN_KEY, token.trim());
    else localStorage.removeItem(TOKEN_KEY);
  } catch {
    // storage unavailable (privacy mode / quota): token just isn't persisted
  }
}

export class InventoryApiError extends Error {
  constructor(
    public readonly status: number,
    message: string,
    public readonly dependents: string[] = [],
  ) {
    super(message);
    this.name = 'InventoryApiError';
  }
}

function headers(contentType?: string): Record<string, string> {
  const token = getInventoryToken();
  return {
    ...(contentType ? { 'Content-Type': contentType } : {}),
    ...(token ? { Authorization: `Bearer ${token}` } : {}),
  };
}

async function toError(res: Response): Promise<InventoryApiError> {
  let message = res.statusText || `HTTP ${res.status}`;
  let dependents: string[] = [];
  try {
    const detail = (await res.json())?.detail;
    if (typeof detail === 'string') message = detail;
    else if (Array.isArray(detail)) {
      message = detail
        .map((item: { loc?: unknown[]; msg?: string }) => {
          const path = (item.loc ?? []).slice(1).join('.');
          const msg = item.msg ?? '';
          return path ? `${path}: ${msg}` : msg;
        })
        .join('; ');
    } else if (detail && typeof detail === 'object') {
      if (typeof detail.message === 'string') message = detail.message;
      dependents = Array.isArray(detail.dependents) ? detail.dependents.map(String) : [];
    }
  } catch {
    // non-JSON error body: keep the status text
  }
  return new InventoryApiError(res.status, message, dependents);
}

async function request<T>(path: string, init: RequestInit = {}, contentType?: string): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, { ...init, headers: headers(contentType) });
  if (!res.ok) throw await toError(res);
  const body = await res.text();
  return (body ? JSON.parse(body) : undefined) as T;
}

export const listItems = <T = unknown>(kind: InventoryKind) => request<T[]>(`/${kind}`);

export const saveItem = (kind: InventoryKind, id: string, body: unknown, create: boolean) =>
  request<WriteResult>(
    `/${kind}/${encodeURIComponent(id)}`,
    { method: create ? 'POST' : 'PUT', body: JSON.stringify(body) },
    'application/json',
  );

export const deleteItem = (kind: InventoryKind, id: string) =>
  request<WriteResult>(`/${kind}/${encodeURIComponent(id)}`, { method: 'DELETE' });

export async function exportInventoryYaml(): Promise<string> {
  const res = await fetch(`${API_BASE}/export`, { headers: headers() });
  if (!res.ok) throw await toError(res);
  return res.text();
}

export const importInventoryYaml = (yaml: string, mode: 'merge' | 'replace', dryRun: boolean) =>
  request<ImportResult>(`/import?mode=${mode}&dry_run=${dryRun}`, { method: 'POST', body: yaml }, 'application/yaml');

export const inventoryQueryKeys = {
  all: ['inventory'] as const,
  kind: (kind: InventoryKind) => ['inventory', kind] as const,
};

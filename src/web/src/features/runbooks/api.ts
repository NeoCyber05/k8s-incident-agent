import { getIntegrationsAdminToken } from '../../api/integrations';

const API_BASE = '/api/v1/runbooks';

export interface RunbookListItem {
  id: string;
  title: string;
  service: string;
  symptoms: string[];
  tags: string[];
  severity: string;
  verified_date: string | null;
  author: string | null;
}

export interface RunbookDetail extends RunbookListItem {
  content: string;
}

export class RunbookApiError extends Error {
  status: number;
  constructor(message: string, status: number) {
    super(message);
    this.status = status;
  }
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const token = getIntegrationsAdminToken();
  const response = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers: {
      ...(init.headers ?? {}),
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
  });
  if (!response.ok) {
    let message = `${response.status} ${response.statusText}`;
    try {
      const body = (await response.json()) as { detail?: unknown };
      if (typeof body.detail === 'string') message = body.detail;
      else if (Array.isArray(body.detail) && body.detail[0]?.msg) message = String(body.detail[0].msg);
    } catch {
      // Keep the HTTP status when the server did not return JSON.
    }
    throw new RunbookApiError(message, response.status);
  }
  if (response.status === 204) return undefined as T;
  return response.json() as Promise<T>;
}

export const listRunbooks = () => request<{ items: RunbookListItem[] }>('');
export const fetchRunbook = (id: string) => request<RunbookDetail>(`/${encodeURIComponent(id)}`);
export const deleteRunbook = (id: string) => request<void>(`/${encodeURIComponent(id)}`, { method: 'DELETE' });
export const updateRunbook = (id: string, content: string, expectedContent: string) =>
  request<RunbookDetail>(`/${encodeURIComponent(id)}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ content, expected_content: expectedContent }),
  });

export function uploadRunbook(file: File, overwrite = false) {
  const form = new FormData();
  form.append('file', file);
  if (overwrite) form.append('overwrite', 'true');
  return request<RunbookDetail>('/upload', { method: 'POST', body: form });
}

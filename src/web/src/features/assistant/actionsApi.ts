import { getIntegrationsAdminToken } from '../../api/integrations';
import type { ActionLifecycleState, ActionTimelineItem } from './types';

export interface ActionRecord {
  id: string;
  action_name: string;
  action_version: string;
  state: ActionLifecycleState;
  fingerprint: string;
  target_summary: string;
  cluster: string;
  namespace: string;
  resource_kind: string;
  resource_name: string;
  arguments: Record<string, unknown>;
  risk: string;
  reason: string;
  expected_impact: string;
  blast_radius: string;
  planned_verification: string;
  rollback_guidance: string;
  failure_code: string | null;
}

function headers(): HeadersInit {
  const token = getIntegrationsAdminToken();
  return {
    Accept: 'application/json',
    'Content-Type': 'application/json',
    ...(token ? { Authorization: `Bearer ${token}` } : {}),
  };
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const response = await fetch(`/api/v1/actions${path}`, {
    ...init,
    headers: { ...headers(), ...(init.headers ?? {}) },
  });
  if (!response.ok) {
    let message = `Action request failed (${response.status})`;
    try {
      const body = await response.json() as { detail?: string; title?: string };
      message = body.detail || body.title || message;
    } catch {
      // Keep the HTTP status when the server did not return JSON.
    }
    throw new Error(message);
  }
  return response.json() as Promise<T>;
}

export function toActionTimelineItem(record: ActionRecord, sequence = 0): ActionTimelineItem {
  return {
    kind: 'action',
    sequence,
    id: record.id,
    fingerprint: record.fingerprint,
    name: record.action_name,
    state: record.state,
    targetSummary: record.target_summary,
    arguments: record.arguments ?? {},
    reason: record.reason,
    risk: record.risk,
    blastRadius: record.blast_radius,
    verificationPlan: record.planned_verification,
    rollbackGuidance: record.rollback_guidance,
    failureCode: record.failure_code ?? undefined,
    cluster: record.cluster,
    namespace: record.namespace,
    resourceKind: record.resource_kind,
    resourceName: record.resource_name,
  };
}

export async function getAction(id: string): Promise<ActionRecord> {
  return request<ActionRecord>(`/${id}`);
}

export async function approveAction(id: string, fingerprint: string, reason: string): Promise<ActionRecord> {
  return request<ActionRecord>(`/${id}/approve`, {
    method: 'POST',
    body: JSON.stringify({ fingerprint, reason }),
  });
}

export async function rejectAction(id: string, fingerprint: string, reason: string): Promise<ActionRecord> {
  return request<ActionRecord>(`/${id}/reject`, {
    method: 'POST',
    body: JSON.stringify({ fingerprint, reason }),
  });
}

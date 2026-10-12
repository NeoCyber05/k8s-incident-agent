import type {
  ActionLifecycleState,
  ActionTimelineItem,
  AssistantStreamEvent,
  TimelineItem,
  ToolTimelineItem,
} from './types';
import type { LlmExecutionSnapshot } from '../llm/types';

function textOf(event: AssistantStreamEvent): string {
  const value = event.payload.message ?? event.payload.content;
  return typeof value === 'string' ? value : '';
}

function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? value as Record<string, unknown>
    : {};
}

function asString(value: unknown, fallback = ''): string {
  return typeof value === 'string' ? value : fallback;
}

function executionOf(value: unknown): LlmExecutionSnapshot | null {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return null;
  const execution = value as Partial<LlmExecutionSnapshot>;
  return typeof execution.requested_model === 'string' && typeof execution.provider === 'string'
    ? execution as LlmExecutionSnapshot
    : null;
}

function mergeAction(existing: ActionTimelineItem | undefined, event: AssistantStreamEvent): ActionTimelineItem {
  const payload = event.payload;
  const id = asString(payload.action_id ?? payload.id, existing?.id ?? '');
  const argumentsValue = asRecord(payload.arguments ?? existing?.arguments);
  return {
    kind: 'action',
    sequence: existing?.sequence ?? event.sequence,
    id,
    fingerprint: asString(payload.fingerprint, existing?.fingerprint ?? ''),
    name: asString(payload.name ?? payload.action_name, existing?.name ?? 'action'),
    state: asString(payload.state, existing?.state ?? 'awaiting_approval') as ActionLifecycleState,
    targetSummary: asString(
      payload.target_summary ?? payload.targetSummary,
      existing?.targetSummary ?? '',
    ),
    arguments: argumentsValue,
    expectedDiff: asString(payload.expected_diff ?? payload.expectedDiff, existing?.expectedDiff ?? '') || undefined,
    reason: asString(payload.reason, existing?.reason ?? ''),
    risk: asString(payload.risk, existing?.risk ?? ''),
    blastRadius: asString(payload.blast_radius ?? payload.blastRadius, existing?.blastRadius ?? ''),
    verificationPlan: asString(
      payload.planned_verification ?? payload.verificationPlan,
      existing?.verificationPlan ?? '',
    ),
    rollbackGuidance: asString(
      payload.rollback_guidance ?? payload.rollbackGuidance,
      existing?.rollbackGuidance ?? '',
    ),
    failureCode: asString(payload.failure_code ?? payload.failureCode, existing?.failureCode ?? '') || undefined,
    resultSummary: asString(payload.summary ?? payload.resultSummary, existing?.resultSummary ?? '') || undefined,
    cluster: asString(payload.cluster, existing?.cluster ?? '') || undefined,
    namespace: asString(payload.namespace, existing?.namespace ?? '') || undefined,
    resourceKind: asString(payload.resource_kind ?? payload.resourceKind, existing?.resourceKind ?? '') || undefined,
    resourceName: asString(payload.resource_name ?? payload.resourceName, existing?.resourceName ?? '') || undefined,
  };
}

function upsertAction(items: TimelineItem[], event: AssistantStreamEvent): TimelineItem[] {
  const id = asString(event.payload.action_id ?? event.payload.id);
  if (!id) return items;
  const existing = items.find((item): item is ActionTimelineItem => item.kind === 'action' && item.id === id);
  const next = mergeAction(existing, event);
  if (existing) {
    return items.map((item) => (item.kind === 'action' && item.id === id ? next : item));
  }
  return [...items, next];
}

export function reduceAssistantEvent(items: TimelineItem[], event: AssistantStreamEvent): TimelineItem[] {
  switch (event.type) {
    case 'run_started':
    case 'run_completed': {
      const execution = executionOf(event.payload.llm_execution);
      if (!execution) return items;
      const existing = items.find((item) => item.kind === 'model' && item.runId === event.run_id);
      const modelItem = {
        kind: 'model' as const,
        sequence: existing?.sequence ?? event.sequence,
        runId: event.run_id,
        execution,
      };
      return existing
        ? items.map((item) => item.kind === 'model' && item.runId === event.run_id ? modelItem : item)
        : [...items, modelItem];
    }
    case 'user_message': {
      const content = asString(event.payload.content ?? event.payload.message);
      const actor =
        event.actor_source && event.actor_id
          ? {
              source: event.actor_source as any,
              actor_id: event.actor_id,
              display_name:
                typeof event.payload.display_name === 'string'
                  ? event.payload.display_name
                  : typeof event.payload.username === 'string'
                  ? event.payload.username
                  : undefined,
            }
          : undefined;
      return content ? [...items, { kind: 'user', sequence: event.sequence, content, actor }] : items;
    }
    case 'agent_message': {
      const content = textOf(event);
      return content ? [...items, { kind: 'agent', sequence: event.sequence, content }] : items;
    }
    case 'tool_started': {
      const id = asString(event.payload.tool_call_id, `${event.run_id}-${event.sequence}`);
      if (items.some((item) => item.kind === 'tool' && item.id === id)) return items;
      const started: ToolTimelineItem = {
        kind: 'tool',
        sequence: event.sequence,
        id,
        name: asString(event.payload.name, 'read_only_tool'),
        status: 'running',
        arguments: asRecord(event.payload.arguments),
      };
      return [...items, started];
    }
    case 'tool_completed': {
      const id = asString(event.payload.tool_call_id);
      return items.map((item) => (item.kind === 'tool' && item.id === id
        ? {
          ...item,
          status: asString(event.payload.status, 'success') as ToolTimelineItem['status'],
          summary: asString(event.payload.summary) || undefined,
          error: asString(event.payload.error) || undefined,
          durationMs: typeof event.payload.duration_ms === 'number' ? event.payload.duration_ms : item.durationMs,
        }
        : item));
    }
    case 'action_proposed':
    case 'approval_resolved':
    case 'action_started':
    case 'action_completed':
    case 'verification_completed':
      return upsertAction(items, event);
    case 'answer_started':
      return [...items, { kind: 'answer', sequence: event.sequence, content: '' }];
    case 'answer_delta': {
      const content = asString(event.payload.content);
      const lastAnswer = [...items].reverse().find((item) => item.kind === 'answer');
      if (!lastAnswer || lastAnswer.kind !== 'answer') return items;
      return items.map((item) => (item.kind === 'answer' && item.sequence === lastAnswer.sequence
        ? { ...item, content: item.content + content }
        : item));
    }
    case 'error': {
      const content = textOf(event) || 'Phiên phân tích gặp lỗi.';
      return [...items, { kind: 'error', sequence: event.sequence, content }];
    }
    default:
      return items;
  }
}

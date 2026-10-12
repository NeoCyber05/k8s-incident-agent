import type { SessionActor } from './sessionTypes';
import type { LlmExecutionSnapshot } from '../llm/types';

export type { SessionActor };

export type AssistantRole = 'user' | 'agent' | 'tool' | 'answer' | 'error';

export type AssistantEventType =
  | 'run_started'
  | 'agent_message'
  | 'tool_started'
  | 'tool_completed'
  | 'action_proposed'
  | 'approval_resolved'
  | 'action_started'
  | 'action_completed'
  | 'verification_completed'
  | 'answer_started'
  | 'answer_delta'
  | 'run_completed'
  | 'error'
  | 'user_message'
  | 'session_updated'
  | 'notification_delivered';

export type ActionLifecycleState =
  | 'proposed'
  | 'awaiting_approval'
  | 'approved'
  | 'rejected'
  | 'expired'
  | 'cancelled'
  | 'executing'
  | 'verifying'
  | 'succeeded'
  | 'failed'
  | 'inconclusive'
  | 'policy_denied';

export interface AssistantStreamEvent {
  session_id?: string;
  run_id: string;
  sequence: number;
  timestamp: string;
  type: AssistantEventType;
  payload: Record<string, unknown>;
  actor_source?: string;
  actor_id?: string;
}

export interface AssistantHistoryMessage {
  role: 'user' | 'assistant';
  content: string;
}

export interface ToolTimelineItem {
  kind: 'tool';
  sequence: number;
  id: string;
  name: string;
  status: 'running' | 'success' | 'empty' | 'error' | 'timeout';
  arguments?: Record<string, unknown>;
  summary?: string;
  error?: string;
  durationMs?: number;
}

export interface ActionTimelineItem {
  kind: 'action';
  sequence: number;
  id: string;
  fingerprint: string;
  name: string;
  state: ActionLifecycleState;
  targetSummary: string;
  arguments: Record<string, unknown>;
  expectedDiff?: string;
  reason: string;
  risk: string;
  blastRadius: string;
  verificationPlan: string;
  rollbackGuidance: string;
  failureCode?: string;
  resultSummary?: string;
  cluster?: string;
  namespace?: string;
  resourceKind?: string;
  resourceName?: string;
}

export type TimelineItem =
  | { kind: 'user'; sequence: number; content: string; actor?: SessionActor }
  | { kind: 'agent' | 'answer'; sequence: number; content: string; actor?: SessionActor }
  | ToolTimelineItem
  | ActionTimelineItem
  | { kind: 'model'; sequence: number; runId: string; execution: LlmExecutionSnapshot }
  | { kind: 'error'; sequence: number; content: string };

export interface StreamCallbacks {
  onEvent: (event: AssistantStreamEvent) => void;
  onError?: (error: Error) => void;
}

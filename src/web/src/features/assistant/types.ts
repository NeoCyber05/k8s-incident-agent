export type AssistantRole = 'user' | 'agent' | 'tool' | 'answer' | 'error';

export type AssistantEventType =
  | 'run_started'
  | 'agent_message'
  | 'tool_started'
  | 'tool_completed'
  | 'answer_started'
  | 'answer_delta'
  | 'run_completed'
  | 'error';

export interface AssistantStreamEvent {
  run_id: string;
  sequence: number;
  timestamp: string;
  type: AssistantEventType;
  payload: Record<string, unknown>;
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

export type TimelineItem =
  | { kind: 'user'; sequence: number; content: string }
  | { kind: 'agent' | 'answer'; sequence: number; content: string }
  | ToolTimelineItem
  | { kind: 'error'; sequence: number; content: string };

export interface StreamCallbacks {
  onEvent: (event: AssistantStreamEvent) => void;
  onError?: (error: Error) => void;
}

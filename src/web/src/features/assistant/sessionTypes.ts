/**
 * TypeScript contracts for durable chat sessions and events matching backend DTOs.
 */

export type SessionScope =
  | { type: 'SYSTEM' }
  | { type: 'TARGET'; target_id: string }
  | { type: 'LAB_SCENARIO'; suite_id: string; scenario_id: string; lab_run_id?: string | null };

export interface ChatSessionSummary {
  id: string;
  kind: 'INCIDENT' | 'ADHOC';
  status: 'ACTIVE' | 'ARCHIVED' | 'CLOSED';
  title: string;
  title_source?: string;
  scope: SessionScope;
  incident_id?: string | null;
  created_by_source?: string;
  created_by_actor_id?: string;
  has_operator_activity: boolean;
  last_activity_at: string;
  archive_after?: string | null;
  created_at?: string;
  updated_at?: string;
  closed_at?: string | null;
  llm_selection?: import('../llm/types').LlmSelection | null;
  llm_selection_revision?: number;
}

export interface SessionActor {
  source: 'WEB' | 'TELEGRAM' | 'AGENT' | 'SYSTEM';
  actor_id: string;
  display_name?: string | null;
}

export interface SessionEventItem {
  id: string;
  session_id: string;
  run_id?: string | null;
  sequence: number;
  type: string;
  payload: Record<string, unknown>;
  actor_source: string;
  actor_id: string;
  created_at: string;
}

export interface SessionListResponse {
  items: ChatSessionSummary[];
  next_cursor?: string | null;
}

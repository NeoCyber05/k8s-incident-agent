export type LlmProviderKind = 'openai_compatible' | 'gemini' | 'openrouter' | 'litellm';
export type LlmPurpose = 'assistant' | 'rca' | 'agent';
export type LlmBindingPurpose = 'default' | LlmPurpose;

export interface LlmSelection {
  connection_id: string;
  model: string | null;
}

export interface LlmExecutionSnapshot {
  purpose: LlmPurpose;
  connection_id: string | null;
  connection_name: string;
  provider: LlmProviderKind;
  requested_model: string;
  response_models: string[];
  selection_source: 'session' | 'purpose' | 'default' | 'legacy' | 'environment' | 'explicit';
  connection_revision: number | null;
  binding_revision: number | null;
  session_revision?: number | null;
  resolved_at: string;
  invocation_status: 'not_called' | 'attempted' | 'responded';
}

export interface LlmModelInfo {
  id: string;
  name: string;
  vendor: string | null;
  kind: 'chat' | 'embedding';
}

export interface LlmConnection {
  id: string;
  name: string;
  provider: LlmProviderKind;
  base_url: string | null;
  model: string;
  timeout_seconds: number;
  enabled: boolean;
  revision: number;
  api_key_configured: boolean;
  api_key_hint: string | null;
  last_test: {
    tested_revision: number;
    tested_model: string;
    tested_at: string;
    ok: boolean;
    latency_ms: number;
    error: string | null;
  } | null;
  model_catalog: { connection_revision: number; items: LlmModelInfo[]; fetched_at: string } | null;
  created_at: string;
  updated_at: string;
}

export interface LlmConnectionDraft {
  name: string;
  provider: LlmProviderKind;
  base_url: string | null;
  model: string;
  timeout_seconds: number;
  api_key?: string;
  clear_api_key?: boolean;
}

export interface LlmBinding {
  purpose: LlmBindingPurpose;
  selection: LlmSelection | null;
  revision: number;
  updated_at: string;
  connection_name: string | null;
  provider: LlmProviderKind | null;
  effective_model: string | null;
  inherits_from: 'default' | 'legacy' | 'environment' | null;
}

export interface ChatModelOption {
  connection_id: string;
  name: string;
  provider: LlmProviderKind;
  default_model: string;
  models: LlmModelInfo[];
  models_source: 'catalog' | 'remote';
  models_updated_at: string | null;
}

export interface ChatModelOptions {
  items: ChatModelOption[];
  assistant_default: LlmExecutionSnapshot | null;
}

export interface LlmUsageConsumer {
  id: string;
  purpose: LlmPurpose;
  availability: 'active' | 'unregistered';
  inherits_from: 'rca' | null;
  configured: LlmExecutionSnapshot | null;
  last_execution: LlmExecutionSnapshot | null;
  parent_run_id: string | null;
}

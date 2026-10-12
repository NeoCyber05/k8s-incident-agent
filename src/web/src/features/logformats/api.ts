import { getIntegrationsAdminToken } from '../../api/integrations';

const API_BASE = '/api/v1/log-formats';

export type ParserKind = 'json' | 'logfmt' | 'regexp' | 'pattern' | 'raw';
export type SemanticField = 'timestamp' | 'severity' | 'message' | 'event_type';
export const SEMANTIC_FIELDS: SemanticField[] = ['timestamp', 'severity', 'message', 'event_type'];
export type SnippetTarget = 'alloy' | 'otel_collector' | 'fluent_bit' | 'curl';
export const SNIPPET_TARGETS: SnippetTarget[] = ['alloy', 'otel_collector', 'fluent_bit', 'curl'];

export interface Multiline {
  first_line_pattern: string;
  max_lines: number;
}

export interface ProfileDraft {
  log_type: string;
  parser: ParserKind;
  parser_expression: string | null;
  field_mapping: Partial<Record<SemanticField, string>>;
  severity_mapping: Record<string, string>;
  multiline: Multiline | null;
}

export interface DetectCandidate {
  detector_id: string;
  parser: ParserKind;
  parser_expression: string | null;
  field_mapping: Partial<Record<SemanticField, string>>;
  severity_mapping: Record<string, string>;
  match_ratio: number;
}

export interface DetectResponse {
  records: string[];
  truncated: boolean;
  multiline: Multiline | null;
  candidates: DetectCandidate[];
  suggest_llm: boolean;
}

export interface PreviewRow {
  index: number;
  matched: boolean;
  fields: Record<string, unknown>;
  semantic: Record<SemanticField, string>;
}

export interface PreviewResponse {
  match_ratio: number;
  rows: PreviewRow[];
  failed_indexes: number[];
  query_templates: Record<string, string>;
}

export interface LogFormat {
  log_type: string;
  parser: ParserKind;
  parser_expression: string | null;
  field_mapping: Partial<Record<SemanticField, string>>;
  severity_mapping: Record<string, string>;
  multiline: Multiline | null;
  query_templates: Record<string, string>;
  builtin: boolean;
  services: string[];
  sample_records?: string[];
  source: { detector_id?: string; llm_assisted?: boolean };
  revision: number | null;
  updated_at: string | null;
}

export interface LlmTarget {
  configured: boolean;
  provider: string;
  model: string;
}

export interface SourceInfo {
  detector_id: string;
  llm_assisted: boolean;
}

export interface SavePayload {
  draft: ProfileDraft;
  services: string[];
  sample_records: string[];
  source: SourceInfo;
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
  if (response.status === 204) return undefined as T;
  return response.json() as Promise<T>;
}

const json = (method: string, body: unknown): RequestInit => ({ method, body: JSON.stringify(body) });
const path = (logType: string) => `/${encodeURIComponent(logType)}`;

export const listLogFormats = () => request<{ items: LogFormat[] }>('');
export const fetchLogFormat = (logType: string) => request<LogFormat>(path(logType));
export const listServices = () => request<{ items: string[] }>('/services');
export const fetchLlmTarget = () => request<LlmTarget>('/llm-target');
export const detectFormat = (sampleText: string) =>
  request<DetectResponse>('/detect', json('POST', { sample_text: sampleText }));
export const previewFormat = (draft: ProfileDraft, records: string[]) =>
  request<PreviewResponse>('/preview', json('POST', { draft, records }));
export const inferWithLlm = (records: string[]) => request<DetectCandidate>('/infer-llm', json('POST', { records }));
export const createLogFormat = (payload: SavePayload) => request<LogFormat>('', json('POST', payload));
export const updateLogFormat = (logType: string, payload: SavePayload, expectedRevision: number) =>
  request<LogFormat>(path(logType), json('PUT', { ...payload, expected_revision: expectedRevision }));
export const deleteLogFormat = (logType: string, force = false) =>
  request<void>(`${path(logType)}?force=${force}`, { method: 'DELETE' });
export const fetchSnippets = (logType: string, service: string, environment: string) =>
  request<{ targets: Record<SnippetTarget, string> }>(
    `${path(logType)}/snippets?${new URLSearchParams({ service, environment }).toString()}`,
  );

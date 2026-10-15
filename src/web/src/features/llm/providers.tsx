import { Cpu, GitFork, Network, Sparkles } from 'lucide-react';
import type { LlmConnection, LlmProviderKind } from './types';

export const PROVIDERS: Record<LlmProviderKind, { name: string; model: string; baseUrl: string | null; keyPlaceholder: string }> = {
  gemini: { name: 'Google Gemini', model: 'gemini-2.5-flash', baseUrl: null, keyPlaceholder: 'AIza…' },
  openrouter: { name: 'OpenRouter', model: '', baseUrl: 'https://openrouter.ai/api/v1', keyPlaceholder: 'sk-or-v1-…' },
  openai_compatible: { name: 'Custom Gateway', model: 'minimax-m3', baseUrl: '', keyPlaceholder: 'sk-…' },
  litellm: { name: 'LiteLLM', model: '', baseUrl: null, keyPlaceholder: 'API key của provider' },
};

export const ProviderMark = ({ provider }: { provider: LlmProviderKind }) => {
  const Icon = provider === 'gemini' ? Sparkles : provider === 'openrouter' ? GitFork : provider === 'openai_compatible' ? Network : Cpu;
  return <span className={`llm-provider-mark is-${provider}`} aria-hidden="true"><Icon size={19} /></span>;
};

export const connectionHealth = (connection: LlmConnection) => {
  if (!connection.enabled) return { label: 'Đang tắt', tone: 'warning' as const };
  if (!connection.api_key_configured) return { label: 'Thiếu API key', tone: 'danger' as const };
  const test = connection.last_test;
  if (!test || test.tested_revision !== connection.revision || test.tested_model !== connection.model) {
    return { label: 'Chưa kiểm tra', tone: 'neutral' as const };
  }
  return test.ok ? { label: 'Kết nối thành công', tone: 'success' as const }
    : { label: 'Kiểm tra thất bại', tone: 'danger' as const };
};

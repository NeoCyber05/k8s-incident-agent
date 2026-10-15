import React from 'react';
import { Activity, CircleCheck, CircleDashed, CircleX, Cpu } from 'lucide-react';
import type { LlmExecutionSnapshot } from './types';
import './llm-shared.css';

interface Props { execution: LlmExecutionSnapshot | null | undefined; compact?: boolean; }

const providerName = (provider: string) => provider === 'gemini'
  ? 'Gemini'
  : provider === 'openai_compatible' ? 'Custom Gateway' : provider === 'openrouter' ? 'OpenRouter' : 'LiteLLM';

export const ModelExecutionInfo: React.FC<Props> = ({ execution, compact = false }) => {
  if (!execution) return <span className="llm-execution-empty">Chưa có thông tin model</span>;
  const status = execution.invocation_status;
  const icon = status === 'responded' ? <CircleCheck size={13} />
    : status === 'attempted' ? <CircleX size={13} />
      : <CircleDashed size={13} />;
  const statusText = status === 'responded' ? 'Đã phản hồi'
    : status === 'attempted' ? 'Đã gửi yêu cầu'
      : 'Chưa gọi model';
  const responseModels = execution.response_models.filter((model) => model !== execution.requested_model);
  return (
    <span className={`llm-execution-info${compact ? ' is-compact' : ''}`} title={`${execution.connection_name} · ${execution.requested_model}`}>
      <Cpu size={13} />
      <span>{providerName(execution.provider)} · <code>{execution.requested_model}</code></span>
      <span className={`llm-execution-status is-${status}`}>
        {status === 'attempted' ? <Activity size={12} /> : icon}{statusText}
      </span>
      {responseModels.map((model) => (
        <span className="llm-execution-response" key={model}>Provider báo: <code>{model}</code></span>
      ))}
    </span>
  );
};

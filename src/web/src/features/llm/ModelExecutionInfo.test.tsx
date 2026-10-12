import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { ModelExecutionInfo } from './ModelExecutionInfo';
import type { LlmExecutionSnapshot } from './types';

const snapshot: LlmExecutionSnapshot = {
  purpose: 'rca', connection_id: 'c1', connection_name: 'Gateway', provider: 'openai_compatible',
  requested_model: 'gateway-alias', response_models: ['upstream-model'], selection_source: 'purpose',
  connection_revision: 3, binding_revision: 4, resolved_at: '2026-10-11T00:00:00Z', invocation_status: 'responded',
};

describe('ModelExecutionInfo', () => {
  it('distinguishes the requested model from the provider response model', () => {
    render(<ModelExecutionInfo execution={snapshot} />);
    const info = screen.getByTitle('Gateway · gateway-alias');
    expect(info).toHaveTextContent(/Custom Gateway\s+·\s+gateway-alias/);
    expect(screen.getByText('Provider báo:')).toBeInTheDocument();
    expect(screen.getByText('upstream-model')).toBeInTheDocument();
    expect(screen.getByText('Đã phản hồi')).toBeInTheDocument();
  });

  it('does not invent model details for old runs', () => {
    render(<ModelExecutionInfo execution={null} />);
    expect(screen.getByText('Chưa có thông tin model')).toBeInTheDocument();
  });

  it('labels resolved but unused configurations as not called', () => {
    render(<ModelExecutionInfo execution={{ ...snapshot, invocation_status: 'not_called', response_models: [] }} />);
    expect(screen.getByText('Chưa gọi model')).toBeInTheDocument();
  });
});

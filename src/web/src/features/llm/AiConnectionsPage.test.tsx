import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { AiConnectionsPage } from './AiConnectionsPage';
import * as api from './api';
import type { LlmBinding, LlmConnection, LlmUsageConsumer } from './types';

vi.mock('./api', () => ({
  createConnection: vi.fn(),
  fetchBindings: vi.fn(),
  fetchConnections: vi.fn(),
  fetchLlmUsage: vi.fn(),
  listDraftModels: vi.fn(),
  refreshConnectionModels: vi.fn(),
  testConnectionDraft: vi.fn(),
  testSavedConnection: vi.fn(),
  updateBinding: vi.fn(),
  updateConnection: vi.fn(),
}));

const connection: LlmConnection = {
  id: 'gemini-ops', name: 'Ops Gemini', provider: 'gemini', base_url: null,
  model: 'gemini-2.5-flash', timeout_seconds: 60, enabled: true, revision: 3,
  api_key_configured: true, api_key_hint: 'AIza…1234', last_test: null,
  model_catalog: { connection_revision: 3, fetched_at: '2026-10-11T00:00:00Z', items: [
    { id: 'gemini-2.5-flash', name: 'Gemini 2.5 Flash', vendor: 'Google', kind: 'chat' },
  ] },
  created_at: '2026-10-10T00:00:00Z', updated_at: '2026-10-11T00:00:00Z',
};

const binding = (purpose: LlmBinding['purpose']): LlmBinding => ({
  purpose, selection: purpose === 'default' ? { connection_id: connection.id, model: null } : null,
  revision: 1, updated_at: '2026-10-11T00:00:00Z', connection_name: purpose === 'default' ? connection.name : null,
  provider: purpose === 'default' ? 'gemini' : null,
  effective_model: purpose === 'default' ? connection.model : null,
  inherits_from: purpose === 'default' ? null : 'default',
});

const usage: LlmUsageConsumer[] = [
  { id: 'assistant_chat', purpose: 'assistant', availability: 'active', inherits_from: null, configured: null, last_execution: null, parent_run_id: null },
  { id: 'rca', purpose: 'rca', availability: 'active', inherits_from: null, configured: null, last_execution: null, parent_run_id: null },
  { id: 'agent', purpose: 'agent', availability: 'unregistered', inherits_from: null, configured: null, last_execution: null, parent_run_id: null },
];

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}><MemoryRouter><AiConnectionsPage /></MemoryRouter></QueryClientProvider>);
}

describe('AiConnectionsPage', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    localStorage.clear();
    vi.mocked(api.fetchConnections).mockResolvedValue([connection]);
    vi.mocked(api.fetchBindings).mockResolvedValue((['default', 'assistant', 'rca', 'agent'] as LlmBinding['purpose'][]).map(binding));
    vi.mocked(api.fetchLlmUsage).mockResolvedValue({ bindings: [], consumers: usage });
  });

  it('opens provider configuration directly without an administration token', async () => {
    renderPage();
    expect(screen.getByRole('heading', { name: 'Provider' })).toBeInTheDocument();
    await screen.findByText('Ops Gemini');
    expect(screen.queryByLabelText(/Token quản trị/)).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Thêm provider' })).toBeEnabled();
  });

  it('saves a separate Custom Gateway profile without changing any system binding', async () => {
    vi.mocked(api.createConnection).mockResolvedValue({
      ...connection, id: 'gateway-1', name: 'Private Gateway', provider: 'openai_compatible',
      base_url: 'https://gateway.example/v1', model: 'qwen-chat', api_key_configured: true,
    });
    renderPage();
    await screen.findByText('Ops Gemini');
    fireEvent.click(screen.getByRole('button', { name: 'Thêm provider' }));
    fireEvent.change(screen.getByLabelText('Provider'), { target: { value: 'openai_compatible' } });
    fireEvent.change(screen.getByLabelText('Tên kết nối'), { target: { value: 'Private Gateway' } });
    fireEvent.change(screen.getByLabelText(/Base URL/), { target: { value: 'https://gateway.example/v1' } });
    fireEvent.change(screen.getByLabelText('API key'), { target: { value: 'test-gateway-key' } });
    fireEvent.change(screen.getByLabelText('Model ID'), { target: { value: 'qwen-chat' } });
    fireEvent.click(screen.getByRole('button', { name: 'Lưu kết nối' }));

    await waitFor(() => expect(api.createConnection).toHaveBeenCalledWith(expect.objectContaining({
      name: 'Private Gateway', provider: 'openai_compatible', base_url: 'https://gateway.example/v1',
      model: 'qwen-chat', api_key: 'test-gateway-key',
    })));
    expect(api.updateBinding).not.toHaveBeenCalled();
  });

  it('routes an RCA binding edit only to RCA and shows agent availability honestly', async () => {
    vi.mocked(api.updateBinding).mockResolvedValue({
      ...binding('rca'), selection: { connection_id: connection.id, model: 'gemini-2.5-flash' },
      connection_name: connection.name, provider: 'gemini', effective_model: 'gemini-2.5-flash',
    });
    renderPage();
    fireEvent.click(await screen.findByRole('tab', { name: /Model theo chức năng/ }));
    await screen.findByRole('heading', { name: 'RCA' });
    const rcaRow = screen.getByRole('heading', { name: 'RCA' }).closest('article');
    if (!rcaRow) throw new Error('RCA binding row is missing');
    fireEvent.change(within(rcaRow).getAllByRole('combobox')[0], { target: { value: connection.id } });
    fireEvent.change(within(rcaRow).getAllByRole('combobox')[1], { target: { value: 'gemini-2.5-flash' } });
    fireEvent.click(within(rcaRow).getByRole('button', { name: 'Lưu' }));

    await waitFor(() => expect(api.updateBinding).toHaveBeenCalledWith(
      'rca', { connection_id: connection.id, model: 'gemini-2.5-flash' }, 1,
    ));
    expect(screen.getByText('Chưa có agent độc lập')).toBeInTheDocument();
  });

  it('surfaces the server guard when a profile used by a binding cannot be disabled', async () => {
    vi.mocked(api.updateConnection).mockRejectedValue(new Error('CONNECTION_IN_USE'));
    renderPage();
    await screen.findByRole('heading', { name: 'Ops Gemini' });
    fireEvent.click(screen.getByRole('button', { name: 'Tắt kết nối' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('CONNECTION_IN_USE');
    expect(api.updateConnection).toHaveBeenCalledWith(connection.id, connection.revision, { enabled: false });
    expect(api.updateBinding).not.toHaveBeenCalled();
  });
});

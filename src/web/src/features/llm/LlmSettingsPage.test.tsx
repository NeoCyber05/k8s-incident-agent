import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { LlmSettingsPage } from './LlmSettingsPage';
import {
  fetchLlmCatalog,
  fetchLlmSettings,
  listLlmModels,
  saveLlmSettings,
  testLlmSettings,
  type LlmSettings,
} from './api';

vi.mock('./api', () => ({
  fetchLlmCatalog: vi.fn(),
  fetchLlmSettings: vi.fn(),
  listLlmModels: vi.fn(),
  resetLlmSettings: vi.fn(),
  saveLlmSettings: vi.fn(),
  testLlmSettings: vi.fn(),
}));

const GATEWAY = 'https://stream-netmind.viettel.vn/aigw/ai/v1';

const environmentSettings: LlmSettings = {
  source: 'environment',
  provider: 'litellm',
  base_url: null,
  model: 'gemini/gemini-2.0-flash',
  timeout_seconds: 30,
  api_key_configured: false,
  api_key_hint: null,
  revision: 0,
  updated_at: null,
  environment_model: 'gemini/gemini-2.0-flash',
  gateway_base_url: GATEWAY,
};

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <LlmSettingsPage />
    </QueryClientProvider>,
  );
}

describe('LlmSettingsPage', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    localStorage.clear();
    vi.mocked(fetchLlmSettings).mockResolvedValue(environmentSettings);
    vi.mocked(fetchLlmCatalog).mockResolvedValue({
      gateway_base_url: GATEWAY,
      models: [
        { id: 'minimax-m3', name: 'MiniMax M3', vendor: 'MiniMaxAI', kind: 'chat' },
        { id: 'glm-5-2', name: 'GLM-5.2', vendor: 'Z.ai', kind: 'chat' },
        { id: 'bge-m3', name: 'BGE-M3', vendor: 'BAAI', kind: 'embedding' },
      ],
      gemini_models: [
        { id: 'gemini-2.5-flash', name: 'Gemini 2.5 Flash', vendor: 'Google', kind: 'chat' },
      ],
    });
  });

  it('switches to Gemini, lists the key\'s models and saves without a base URL', async () => {
    localStorage.setItem('integrations_admin_token', 'admin');
    vi.mocked(listLlmModels).mockResolvedValue({
      items: [
        { id: 'gemini-2.5-pro', name: 'Gemini 2.5 Pro', vendor: 'Google', kind: 'chat' },
        { id: 'text-embedding-004', name: 'Text Embedding 004', vendor: 'Google', kind: 'embedding' },
      ],
      total: 2,
    });
    vi.mocked(saveLlmSettings).mockResolvedValue({
      ...environmentSettings,
      source: 'database',
      provider: 'gemini',
      model: 'gemini-2.5-pro',
      api_key_configured: true,
      api_key_hint: 'AIza…wxyz',
      revision: 1,
    });
    renderPage();

    fireEvent.change(await screen.findByLabelText('Kiểu kết nối'), { target: { value: 'gemini' } });
    expect(screen.queryByLabelText('Base URL')).not.toBeInTheDocument();
    expect(screen.getByLabelText('Model')).toHaveValue('gemini-2.5-flash');

    fireEvent.change(screen.getByLabelText('API key'), { target: { value: 'AIza-secret-wxyz' } });
    fireEvent.click(screen.getByRole('button', { name: /Lấy danh sách model/ }));
    await waitFor(() => expect(listLlmModels).toHaveBeenCalledWith(
      expect.objectContaining({ provider: 'gemini', base_url: null, api_key: 'AIza-secret-wxyz' }),
    ));
    expect(await screen.findByRole('option', { name: /Gemini 2.5 Pro/ })).toBeInTheDocument();
    expect(screen.queryByRole('option', { name: /Text Embedding/ })).not.toBeInTheDocument();

    fireEvent.change(screen.getByLabelText('Model'), { target: { value: 'gemini-2.5-pro' } });
    fireEvent.click(screen.getByRole('button', { name: /Lưu cấu hình/ }));
    await waitFor(() => expect(saveLlmSettings).toHaveBeenCalledWith({
      provider: 'gemini',
      base_url: null,
      model: 'gemini-2.5-pro',
      timeout_seconds: 60,
      api_key: 'AIza-secret-wxyz',
    }));
  });

  it('asks for the admin token before loading settings', () => {
    renderPage();
    expect(screen.getByText('Cần token quản trị')).toBeInTheDocument();
    expect(fetchLlmSettings).not.toHaveBeenCalled();
  });

  it('prefills the internal gateway and saves the chosen model with the key', async () => {
    localStorage.setItem('integrations_admin_token', 'admin');
    vi.mocked(saveLlmSettings).mockResolvedValue({
      ...environmentSettings,
      source: 'database',
      provider: 'openai_compatible',
      base_url: GATEWAY,
      model: 'glm-5-2',
      api_key_configured: true,
      api_key_hint: 'sk-…abcd',
      revision: 1,
    });
    renderPage();

    const model = await screen.findByLabelText('Model');
    expect(screen.getByLabelText('Base URL')).toHaveValue(GATEWAY);
    expect(screen.queryByRole('option', { name: /BGE-M3/ })).not.toBeInTheDocument();

    fireEvent.change(model, { target: { value: 'glm-5-2' } });
    fireEvent.change(screen.getByLabelText('API key'), { target: { value: 'sk-secret-abcd' } });
    fireEvent.click(screen.getByRole('button', { name: /Lưu cấu hình/ }));

    await waitFor(() => expect(saveLlmSettings).toHaveBeenCalledWith({
      provider: 'openai_compatible',
      base_url: GATEWAY,
      model: 'glm-5-2',
      timeout_seconds: 60,
      api_key: 'sk-secret-abcd',
    }));
    expect(await screen.findByText('sk-…abcd')).toBeInTheDocument();
  });

  it('shows the gateway error when the connection test fails', async () => {
    localStorage.setItem('integrations_admin_token', 'admin');
    vi.mocked(testLlmSettings).mockResolvedValue({
      ok: false,
      model: 'minimax-m3',
      latency_ms: 12,
      reply: null,
      error: '401 Unauthorized: API key sai',
    });
    renderPage();

    fireEvent.click(await screen.findByRole('button', { name: /Kiểm tra kết nối/ }));
    expect(await screen.findByText(/401 Unauthorized: API key sai/)).toBeInTheDocument();
  });
});

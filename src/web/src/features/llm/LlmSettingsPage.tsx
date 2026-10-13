import React, { useEffect, useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { CheckCircle2, Eye, EyeOff, ListRestart, PlugZap, RotateCw, Save, ShieldCheck, Undo2 } from 'lucide-react';
import { PageHeader } from '../../components/PageHeader';
import { StatePanel } from '../../components/StatePanel';
import { StatusBadge } from '../../components/StatusBadge';
import { StatusSummary } from '../../components/StatusSummary';
import { Toolbar } from '../../components/Toolbar';
import { getIntegrationsAdminToken, setIntegrationsAdminToken } from '../../api/integrations';
import {
  fetchLlmCatalog,
  fetchLlmSettings,
  listLlmModels,
  resetLlmSettings,
  saveLlmSettings,
  testLlmSettings,
  type LlmModelInfo,
  type LlmProviderKind,
  type LlmSettings,
  type LlmSettingsUpdate,
  type LlmTestResult,
} from './api';
import '../integrations/integrations.css';
import './llm.css';

const CUSTOM_MODEL = '__custom__';
const DEFAULT_MODEL: Record<LlmProviderKind, string> = {
  openrouter: '',
  openai_compatible: 'minimax-m3',
  gemini: 'gemini-2.5-flash',
  litellm: '',
};
const PROVIDER_TITLE: Record<LlmProviderKind, string> = {
  openrouter: 'OpenRouter',
  openai_compatible: 'AI Gateway nội bộ',
  gemini: 'Google Gemini',
  litellm: 'LiteLLM',
};
const KEY_PLACEHOLDER: Record<LlmProviderKind, string> = {
  openrouter: 'sk-or-v1-…',
  openai_compatible: 'sk-…',
  gemini: 'AIza…',
  litellm: 'API key của provider',
};

interface Draft {
  provider: LlmProviderKind;
  baseUrl: string;
  model: string;
  timeoutSeconds: string;
  apiKey: string;
  clearApiKey: boolean;
}

function draftFrom(settings: LlmSettings): Draft {
  const gatewayDefault = settings.source === 'environment';
  return {
    provider: gatewayDefault ? 'openai_compatible' : settings.provider,
    baseUrl: gatewayDefault ? settings.gateway_base_url : settings.base_url ?? '',
    model: gatewayDefault ? 'minimax-m3' : settings.model,
    timeoutSeconds: String(gatewayDefault ? 60 : settings.timeout_seconds),
    apiKey: '',
    clearApiKey: false,
  };
}

function toRequest(draft: Draft): LlmSettingsUpdate {
  return {
    provider: draft.provider,
    base_url: draft.baseUrl.trim() || null,
    model: draft.model.trim(),
    timeout_seconds: Number(draft.timeoutSeconds) || 60,
    ...(draft.apiKey.trim() ? { api_key: draft.apiKey.trim() } : {}),
    ...(draft.clearApiKey ? { clear_api_key: true } : {}),
  };
}

export const LlmSettingsPage: React.FC = () => {
  const queryClient = useQueryClient();
  const [adminToken, setAdminToken] = useState(getIntegrationsAdminToken());
  const [savedAdminToken, setSavedAdminToken] = useState(adminToken);
  const hasAdminToken = Boolean(savedAdminToken.trim());

  const settingsQuery = useQuery({ queryKey: ['llm', 'settings'], queryFn: fetchLlmSettings, enabled: hasAdminToken });
  const catalogQuery = useQuery({ queryKey: ['llm', 'catalog'], queryFn: fetchLlmCatalog, enabled: hasAdminToken });
  const settings = settingsQuery.data;

  const [draft, setDraft] = useState<Draft | null>(null);
  const [showKey, setShowKey] = useState(false);
  const [remote, setRemote] = useState<{ provider: LlmProviderKind; items: LlmModelInfo[] } | null>(null);
  const [customModel, setCustomModel] = useState(false);
  const [testResult, setTestResult] = useState<LlmTestResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);

  useEffect(() => {
    if (settings && draft === null) setDraft(draftFrom(settings));
  }, [settings, draft]);

  const provider = draft?.provider ?? 'openai_compatible';
  const remoteModels = remote?.provider === provider ? remote.items : null;
  const models = useMemo(() => {
    if (remoteModels) return remoteModels;
    const catalog = catalogQuery.data;
    return (provider === 'gemini' ? catalog?.gemini_models : catalog?.models) ?? [];
  }, [remoteModels, catalogQuery.data, provider]);
  const chatModels = models.filter((model) => model.kind === 'chat');
  const modelListed = draft ? chatModels.some((model) => model.id === draft.model) : false;
  const canListModels = provider === 'openai_compatible' || provider === 'gemini';
  const showCustomInput = !canListModels || customModel || (draft !== null && !modelListed);

  const update = (patch: Partial<Draft>) => {
    setDraft((current) => (current ? { ...current, ...patch } : current));
    setTestResult(null);
    setSaved(false);
  };

  const switchProvider = (next: LlmProviderKind) => {
    if (!draft || next === draft.provider) return;
    const savedForNext = settings?.source === 'database' && settings.provider === next;
    setCustomModel(false);
    update({
      provider: next,
      baseUrl: savedForNext
        ? settings.base_url ?? ''
        : next === 'openai_compatible' ? settings?.gateway_base_url ?? '' : '',
      model: savedForNext ? settings.model : DEFAULT_MODEL[next],
      // Keys are provider-specific: never send the one typed for another provider.
      apiKey: '',
      clearApiKey: false,
    });
  };

  const onFailure = (failure: Error) => setError(failure.message);

  const saveMutation = useMutation({
    mutationFn: () => saveLlmSettings(toRequest(draft as Draft)),
    onSuccess: (next) => {
      setError(null);
      setSaved(true);
      setDraft(draftFrom(next));
      queryClient.setQueryData(['llm', 'settings'], next);
    },
    onError: onFailure,
  });

  const testMutation = useMutation({
    mutationFn: () => testLlmSettings(toRequest(draft as Draft)),
    onSuccess: (result) => {
      setError(null);
      setTestResult(result);
    },
    onError: onFailure,
  });

  const modelsMutation = useMutation({
    mutationFn: async () => {
      const request = toRequest(draft as Draft);
      return { provider: request.provider, items: (await listLlmModels(request)).items };
    },
    onSuccess: (result) => {
      setError(null);
      setRemote(result);
    },
    onError: onFailure,
  });

  const resetMutation = useMutation({
    mutationFn: resetLlmSettings,
    onSuccess: (next) => {
      setError(null);
      setRemote(null);
      setDraft(draftFrom(next));
      queryClient.setQueryData(['llm', 'settings'], next);
    },
    onError: onFailure,
  });

  const saveToken = () => {
    setIntegrationsAdminToken(adminToken);
    setSavedAdminToken(adminToken.trim());
    queryClient.invalidateQueries({ queryKey: ['llm'] });
  };

  const busy = saveMutation.isPending || testMutation.isPending || modelsMutation.isPending || resetMutation.isPending;
  const loadError = settingsQuery.error || catalogQuery.error;
  const keyPlaceholder = settings?.source === 'database' && settings.api_key_configured && settings.provider === provider
    ? `Đã lưu ${settings.api_key_hint ?? ''} — để trống để giữ nguyên`
    : KEY_PLACEHOLDER[provider];

  return (
    <div className="integrations-page llm-page">
      <PageHeader
        eyebrow="Hệ thống"
        title="Mô hình AI"
        description="Chọn provider, model và API key mà trợ lý, RCA và các agent dùng — AI Gateway nội bộ, Google Gemini hoặc provider bất kỳ qua LiteLLM."
        actions={
          <button
            type="button"
            className="button button-icon"
            onClick={() => void settingsQuery.refetch()}
            disabled={!hasAdminToken || settingsQuery.isFetching}
            aria-label="Làm mới cấu hình AI"
          >
            <RotateCw size={15} className={settingsQuery.isFetching ? 'is-spinning' : ''} />
          </button>
        }
      />

      {settings ? (
        <section aria-label="Cấu hình AI đang dùng">
          <StatusSummary
            items={[
              {
                label: 'Nguồn cấu hình',
                value: settings.source === 'database'
                  ? <StatusBadge tone="success">Giao diện</StatusBadge>
                  : <StatusBadge tone="neutral">Biến môi trường</StatusBadge>,
              },
              { label: 'Model đang dùng', value: <span className="mono">{settings.model}</span> },
              {
                label: 'API key',
                value: settings.api_key_configured
                  ? <span className="mono">{settings.api_key_hint ?? 'từ .env'}</span>
                  : <StatusBadge tone="warning">Chưa có</StatusBadge>,
              },
              {
                label: 'Cập nhật',
                value: settings.updated_at ? new Date(settings.updated_at).toLocaleString('vi-VN') : '—',
              },
            ]}
          />
        </section>
      ) : null}

      {!hasAdminToken ? (
        <section className="integrations-panel" aria-label="Token quản trị">
          <StatePanel
            state="insufficient"
            title="Cần token quản trị"
            description="Cấu hình AI dùng chung token quản trị với trang Integrations."
          />
          <div className="integrations-form integrations-admin">
            <div className="integrations-field">
              <label htmlFor="llm-admin-token">Token quản trị</label>
              <input
                id="llm-admin-token"
                className="select"
                type="password"
                value={adminToken}
                onChange={(event) => setAdminToken(event.target.value)}
                autoComplete="off"
              />
            </div>
            <button className="button button-primary" type="button" onClick={saveToken}>
              <ShieldCheck size={14} /> Lưu token
            </button>
          </div>
        </section>
      ) : null}

      {loadError ? (
        <StatePanel state="error" title="Không tải được cấu hình AI" description={(loadError as Error).message} />
      ) : null}
      {hasAdminToken && settingsQuery.isLoading ? <StatePanel state="loading" title="Đang tải cấu hình AI…" /> : null}
      {error ? <StatePanel state="error" title="Thao tác thất bại" description={error} /> : null}

      {draft ? (
        <section className="integrations-panel" aria-labelledby="llm-connection-title">
          <Toolbar>
            <div className="integrations-panel-copy">
              <p className="integrations-kicker">Kết nối</p>
              <h2 id="llm-connection-title">{PROVIDER_TITLE[provider]}</h2>
              <p>API key được mã hoá khi lưu và không bao giờ trả về trình duyệt.</p>
            </div>
          </Toolbar>

          <form
            className="integrations-form llm-form"
            onSubmit={(event) => {
              event.preventDefault();
              saveMutation.mutate();
            }}
          >
            <div className="integrations-field">
              <label htmlFor="llm-provider">Kiểu kết nối</label>
              <select
                id="llm-provider"
                className="select"
                value={draft.provider}
                onChange={(event) => switchProvider(event.target.value as LlmProviderKind)}
              >
                <option value="openai_compatible">OpenAI-compatible (AI Gateway nội bộ)</option>
                <option value="gemini">Google Gemini (AI Studio API key)</option>
                <option value="litellm">LiteLLM — model ID có tiền tố provider</option>
              </select>
            </div>

            {provider !== 'gemini' ? (
            <div className="integrations-field">
              <label htmlFor="llm-base-url">Base URL</label>
              <div className="llm-inline">
                <input
                  id="llm-base-url"
                  className="select mono"
                  value={draft.baseUrl}
                  onChange={(event) => update({ baseUrl: event.target.value })}
                  placeholder={settings?.gateway_base_url}
                />
                <button
                  type="button"
                  className="button"
                  onClick={() => {
                    if (provider === 'openai_compatible') update({ baseUrl: settings?.gateway_base_url ?? '' });
                    else {
                      switchProvider('openai_compatible');
                      update({ baseUrl: settings?.gateway_base_url ?? '' });
                    }
                  }}
                >
                  <Undo2 size={14} /> Gateway nội bộ
                </button>
              </div>
              <small>
                {provider === 'litellm'
                  ? 'Tuỳ chọn — để trống để LiteLLM dùng endpoint mặc định của provider.'
                  : 'Không phân giải được tên miền trong mạng nội bộ? Trỏ stream-netmind.viettel.vn → 10.255.62.213 (hosts / extra_hosts).'}
              </small>
            </div>
            ) : null}

            <div className="integrations-field">
              <label htmlFor="llm-api-key">API key</label>
              <div className="llm-inline">
                <input
                  id="llm-api-key"
                  className="select mono"
                  type={showKey ? 'text' : 'password'}
                  value={draft.apiKey}
                  onChange={(event) => update({ apiKey: event.target.value, clearApiKey: false })}
                  placeholder={keyPlaceholder}
                  autoComplete="off"
                  spellCheck={false}
                />
                <button
                  type="button"
                  className="button button-icon"
                  onClick={() => setShowKey((value) => !value)}
                  aria-label={showKey ? 'Ẩn API key' : 'Hiện API key'}
                >
                  {showKey ? <EyeOff size={14} /> : <Eye size={14} />}
                </button>
              </div>
              {settings?.source === 'database' && settings.api_key_configured ? (
                <label className="llm-check">
                  <input
                    type="checkbox"
                    checked={draft.clearApiKey}
                    onChange={(event) => update({ clearApiKey: event.target.checked, apiKey: '' })}
                  />
                  Xoá API key đã lưu
                </label>
              ) : null}
            </div>

            <div className="integrations-field">
              <label htmlFor="llm-model">Model</label>
              <div className="llm-inline">
                {canListModels ? (
                  <select
                    id="llm-model"
                    className="select"
                    value={showCustomInput ? CUSTOM_MODEL : draft.model}
                    onChange={(event) => {
                      const value = event.target.value;
                      setCustomModel(value === CUSTOM_MODEL);
                      if (value !== CUSTOM_MODEL) update({ model: value });
                    }}
                  >
                    {chatModels.map((model) => (
                      <option key={model.id} value={model.id}>
                        {model.name} · {model.id}{model.vendor ? ` (${model.vendor})` : ''}
                      </option>
                    ))}
                    <option value={CUSTOM_MODEL}>Nhập model ID khác…</option>
                  </select>
                ) : null}
                <button
                  type="button"
                  className="button"
                  onClick={() => modelsMutation.mutate()}
                  disabled={busy || !canListModels}
                >
                  <ListRestart size={14} /> {modelsMutation.isPending ? 'Đang lấy…' : 'Lấy danh sách model'}
                </button>
              </div>
              {showCustomInput ? (
                <input
                  aria-label="Model ID"
                  className="select mono"
                  value={draft.model}
                  onChange={(event) => update({ model: event.target.value })}
                  placeholder={provider === 'litellm' ? 'anthropic/claude-sonnet-5' : DEFAULT_MODEL[provider]}
                />
              ) : null}
              <small>
                {remoteModels
                  ? `${chatModels.length} model chat key này được phép gọi.`
                  : provider === 'gemini'
                    ? 'Danh sách gợi ý; nhập API key rồi bấm “Lấy danh sách model” để tải toàn bộ model Gemini key được dùng.'
                    : provider === 'litellm'
                      ? 'Nhập model ID kèm tiền tố provider của LiteLLM.'
                      : 'Danh sách mặc định của gateway; bấm “Lấy danh sách model” để xem model key được phép dùng.'}
              </small>
            </div>

            <div className="integrations-field llm-timeout">
              <label htmlFor="llm-timeout">Timeout (giây)</label>
              <input
                id="llm-timeout"
                className="select"
                type="number"
                min={1}
                max={600}
                value={draft.timeoutSeconds}
                onChange={(event) => update({ timeoutSeconds: event.target.value })}
              />
            </div>

            {testResult ? (
              <div className={`llm-test-result ${testResult.ok ? 'is-ok' : 'is-failed'}`} role="status">
                {testResult.ok ? (
                  <>
                    <CheckCircle2 size={14} /> Kết nối thành công tới <code>{testResult.model}</code> ({testResult.latency_ms} ms)
                    {testResult.reply ? <> — phản hồi: “{testResult.reply}”</> : null}
                  </>
                ) : (
                  <>Kết nối thất bại: {testResult.error}</>
                )}
              </div>
            ) : null}

            <div className="llm-actions">
              <button type="button" className="button" onClick={() => testMutation.mutate()} disabled={busy || !draft.model.trim()}>
                <PlugZap size={14} /> {testMutation.isPending ? 'Đang kiểm tra…' : 'Kiểm tra kết nối'}
              </button>
              <button type="submit" className="button button-primary" disabled={busy || !draft.model.trim()}>
                {saved ? <CheckCircle2 size={14} /> : <Save size={14} />}
                {saved ? 'Đã lưu' : 'Lưu cấu hình'}
              </button>
              {settings?.source === 'database' ? (
                <button
                  type="button"
                  className="button button-ghost"
                  onClick={() => resetMutation.mutate()}
                  disabled={busy}
                >
                  Khôi phục cấu hình .env ({settings.environment_model})
                </button>
              ) : null}
            </div>
          </form>
        </section>
      ) : null}
    </div>
  );
};

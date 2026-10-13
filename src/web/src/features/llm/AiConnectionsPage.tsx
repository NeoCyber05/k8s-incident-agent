import React, { useEffect, useMemo, useRef, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Activity, CheckCircle2, ChevronDown, CircleAlert, Eye, EyeOff, KeyRound, ListRestart, Plus, RefreshCw, Save, Search, Waypoints, X } from 'lucide-react';
import { PageHeader } from '../../components/PageHeader';
import { StatePanel } from '../../components/StatePanel';
import { StatusBadge } from '../../components/StatusBadge';
import {
  createConnection, fetchBindings, fetchConnections, fetchLlmUsage, listDraftModels,
  refreshConnectionModels, testConnectionDraft, testSavedConnection, updateBinding,
  updateConnection, type LlmConnectionMutation, type LlmTestResult,
} from './api';
import type { LlmBinding, LlmBindingPurpose, LlmConnection, LlmConnectionDraft, LlmModelInfo, LlmProviderKind, LlmSelection } from './types';
import { ModelExecutionInfo } from './ModelExecutionInfo';
import { connectionHealth, PROVIDERS, ProviderMark } from './providers';
import '../integrations/integrations.css';
import './llm.css';
import './llm-shared.css';
import './providers.css';

type Tab = 'connections' | 'bindings';
interface Draft extends LlmConnectionDraft { api_key: string; clear_api_key: boolean; }
const providerName = (provider: LlmProviderKind) => PROVIDERS[provider].name;
const blankDraft = (provider: LlmProviderKind = 'gemini'): Draft => ({
  name: provider === 'gemini' ? 'Gemini' : providerName(provider),
  provider,
  base_url: PROVIDERS[provider].baseUrl,
  model: PROVIDERS[provider].model,
  timeout_seconds: 60,
  api_key: '',
  clear_api_key: false,
});
const draftFrom = (connection: LlmConnection): Draft => ({
  name: connection.name,
  provider: connection.provider,
  base_url: connection.base_url,
  model: connection.model,
  timeout_seconds: connection.timeout_seconds,
  api_key: '',
  clear_api_key: false,
});
const profilePayload = (draft: Draft): LlmConnectionMutation => ({
  name: draft.name.trim(), provider: draft.provider,
  base_url: draft.provider === 'gemini' ? null : draft.base_url?.trim() || null,
  model: draft.model.trim(), timeout_seconds: Number(draft.timeout_seconds),
  ...(draft.api_key.trim() ? { api_key: draft.api_key.trim() } : {}),
  ...(draft.clear_api_key ? { clear_api_key: true } : {}),
});
const draftPayload = (draft: Draft) => {
  const { name: _name, ...payload } = profilePayload(draft);
  return payload;
};
const sameSelection = (a: LlmSelection | null, b: LlmSelection | null) =>
  a?.connection_id === b?.connection_id && a?.model === b?.model;

export const AiConnectionsPage: React.FC = () => {
  const queryClient = useQueryClient();
  const [tab, setTab] = useState<Tab>('connections');
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [testResult, setTestResult] = useState<LlmTestResult | null>(null);
  const [operationError, setOperationError] = useState<string | null>(null);
  const [showKey, setShowKey] = useState(false);
  const [remoteModels, setRemoteModels] = useState<LlmModelInfo[] | null>(null);
  const [modelSearch, setModelSearch] = useState('');
  const [bindingDrafts, setBindingDrafts] = useState<Record<string, LlmSelection | null>>({});
  const loadedProfileId = useRef<string | null>(null);

  const connectionsQuery = useQuery({ queryKey: ['llm', 'connections'], queryFn: fetchConnections });
  const bindingsQuery = useQuery({ queryKey: ['llm', 'bindings'], queryFn: fetchBindings });
  const usageQuery = useQuery({ queryKey: ['llm', 'usage'], queryFn: fetchLlmUsage });
  const connections = connectionsQuery.data ?? [];
  const selected = connections.find((connection) => connection.id === selectedId) ?? null;
  const baseline = useMemo(() => selected ? draftFrom(selected) : null, [selected]);
  const isDirty = Boolean(draft && JSON.stringify(draft) !== JSON.stringify(baseline ?? blankDraft(draft.provider)));
  const catalogModels = remoteModels ?? (
    selected && draft?.provider === selected.provider && selected.model_catalog?.connection_revision === selected.revision
      ? selected.model_catalog.items
      : draft?.provider === 'gemini'
      ? [{ id: 'gemini-2.5-flash', name: 'Gemini 2.5 Flash', vendor: 'Google', kind: 'chat' as const }]
      : draft?.provider === 'openai_compatible'
        ? [{ id: 'minimax-m3', name: 'MiniMax M3', vendor: 'MiniMaxAI', kind: 'chat' as const }]
        : []
  );
  const chatModels = catalogModels.filter((model) => model.kind === 'chat');
  const filteredModels = chatModels.filter((model) => `${model.name} ${model.id} ${model.vendor ?? ''}`.toLowerCase().includes(modelSearch.trim().toLowerCase()));
  const modelIsListed = Boolean(draft && chatModels.some((model) => model.id === draft.model));
  const savedTest = selected?.last_test;
  const currentTest = testResult ?? (!isDirty && savedTest?.tested_revision === selected?.revision && savedTest?.tested_model === draft?.model ? savedTest : null);

  useEffect(() => {
    if (!creating && !selectedId && connections.length) setSelectedId(connections[0].id);
  }, [connections, creating, selectedId]);
  useEffect(() => {
    if (creating) {
      loadedProfileId.current = null;
      return;
    }
    if (selected && loadedProfileId.current !== selected.id) {
      loadedProfileId.current = selected.id;
      setDraft(draftFrom(selected));
      setRemoteModels(null);
      setModelSearch('');
      setTestResult(null);
      setOperationError(null);
    }
  }, [creating, selected]);
  useEffect(() => {
    if (bindingsQuery.data) {
      setBindingDrafts(Object.fromEntries(bindingsQuery.data.map((binding) => [binding.purpose, binding.selection])));
    }
  }, [bindingsQuery.data]);

  const invalidate = () => {
    void queryClient.invalidateQueries({ queryKey: ['llm', 'connections'] });
    void queryClient.invalidateQueries({ queryKey: ['llm', 'bindings'] });
    void queryClient.invalidateQueries({ queryKey: ['llm', 'usage'] });
    void queryClient.invalidateQueries({ queryKey: ['llm', 'chat-options'] });
  };
  const saveMutation = useMutation({
    mutationFn: async () => {
      const payload = profilePayload(draft!);
      const { provider: _provider, ...changes } = payload;
      return creating || !selected
        ? createConnection(payload)
        : updateConnection(selected.id, selected.revision, changes);
    },
    onSuccess: (connection) => {
      setOperationError(null);
      setSelectedId(connection.id);
      setCreating(false);
      loadedProfileId.current = connection.id;
      setDraft(draftFrom(connection));
      setTestResult(null);
      invalidate();
    },
    onError: (error) => setOperationError(error instanceof Error ? error.message : 'Không lưu được kết nối.'),
  });
  const testMutation = useMutation({
    mutationFn: () => {
      const payload = draftPayload(draft!);
      return !creating && selected && !isDirty
        ? testSavedConnection(selected.id, selected.revision, draft?.model)
        : testConnectionDraft(payload, !creating ? selected?.id : undefined, !creating ? selected?.revision : undefined);
    },
    onSuccess: (result) => {
      setOperationError(null);
      setTestResult(result);
      if (!creating && !isDirty) invalidate();
    },
    onError: (error) => setOperationError(error instanceof Error ? error.message : 'Không kiểm tra được kết nối.'),
  });
  const modelsMutation = useMutation({
    mutationFn: () => creating || isDirty
      ? listDraftModels(draftPayload(draft!), !creating ? selected?.id : undefined, !creating ? selected?.revision : undefined)
      : refreshConnectionModels(selected!.id),
    onSuccess: ({ items }) => {
      setRemoteModels(items);
      setOperationError(null);
      if (!creating && !isDirty) invalidate();
    },
    onError: (error) => setOperationError(error instanceof Error ? error.message : 'Không lấy được danh sách model.'),
  });
  const bindingMutation = useMutation({
    mutationFn: ({ purpose, selection, revision }: { purpose: LlmBindingPurpose; selection: LlmSelection | null; revision: number }) =>
      updateBinding(purpose, selection, revision),
    onSuccess: () => {
      setOperationError(null);
      void queryClient.invalidateQueries({ queryKey: ['llm', 'bindings'] });
      void queryClient.invalidateQueries({ queryKey: ['llm', 'usage'] });
      void queryClient.invalidateQueries({ queryKey: ['llm', 'chat-options'] });
    },
    onError: (error) => {
      setOperationError(error instanceof Error ? error.message : 'Không lưu được model theo chức năng.');
      void queryClient.invalidateQueries({ queryKey: ['llm', 'bindings'] });
    },
  });
  const enabledMutation = useMutation({
    mutationFn: ({ connection, enabled }: { connection: LlmConnection; enabled: boolean }) =>
      updateConnection(connection.id, connection.revision, { enabled }),
    onSuccess: (updated) => {
      setOperationError(null);
      setSelectedId(updated.id);
      setDraft(draftFrom(updated));
      loadedProfileId.current = updated.id;
      invalidate();
    },
    onError: (error) => setOperationError(error instanceof Error ? error.message : 'Không đổi được trạng thái kết nối.'),
  });
  const busy = saveMutation.isPending || testMutation.isPending || modelsMutation.isPending || enabledMutation.isPending;

  const moveTab = (current: Tab, key: string) => {
    const tabs: Tab[] = ['connections', 'bindings'];
    const index = tabs.indexOf(current);
    const nextIndex = key === 'Home' ? 0 : key === 'End' ? tabs.length - 1
      : key === 'ArrowRight' ? (index + 1) % tabs.length : (index + tabs.length - 1) % tabs.length;
    const next = tabs[nextIndex];
    setTab(next);
    document.getElementById(`llm-tab-${next}`)?.focus();
  };
  const chooseConnection = (connection: LlmConnection) => {
    if (isDirty && !window.confirm('Bạn có thay đổi chưa lưu. Bỏ thay đổi và mở kết nối khác?')) return;
    setCreating(false);
    setSelectedId(connection.id);
    loadedProfileId.current = null;
  };
  const startNew = () => {
    if (isDirty && !window.confirm('Bạn có thay đổi chưa lưu. Bỏ thay đổi và tạo kết nối mới?')) return;
    setCreating(true);
    setSelectedId(null);
    setDraft(blankDraft('gemini'));
    setTestResult(null);
    setRemoteModels(null);
    setModelSearch('');
    setOperationError(null);
  };
  const updateDraft = (patch: Partial<Draft>) => {
    setDraft((current) => current ? { ...current, ...patch } : current);
    setTestResult(null);
  };
  const changeProvider = (provider: LlmProviderKind) => {
    setDraft(blankDraft(provider));
    setRemoteModels(null);
    setModelSearch('');
    setShowKey(false);
    setTestResult(null);
    setOperationError(null);
  };
  const updateBindingDraft = (purpose: LlmBindingPurpose, selection: LlmSelection | null) => {
    setBindingDrafts((current) => ({ ...current, [purpose]: selection }));
  };
  const bindingRows = bindingsQuery.data ?? [];
  const consumerByPurpose = useMemo(() => Object.fromEntries((usageQuery.data?.consumers ?? []).map((consumer) => [consumer.purpose, consumer])), [usageQuery.data]);
  const recentExecutions = (usageQuery.data?.consumers ?? []).filter((consumer) => consumer.availability === 'active' && consumer.last_execution);

  return (
    <div className="integrations-page llm-page llm-connections-page">
      <PageHeader
        title="Provider"
        actions={<button type="button" className="button button-icon" aria-label="Làm mới cấu hình" onClick={invalidate}><RefreshCw size={14} /></button>}
      />

          <div className="llm-tabs" role="tablist" aria-label="Quản lý cấu hình AI">
            <button id="llm-tab-connections" type="button" role="tab" aria-controls="llm-panel-connections" aria-selected={tab === 'connections'} tabIndex={tab === 'connections' ? 0 : -1} className={tab === 'connections' ? 'is-active' : ''} onClick={() => setTab('connections')} onKeyDown={(event) => { if (['ArrowRight', 'ArrowLeft', 'Home', 'End'].includes(event.key)) { event.preventDefault(); moveTab('connections', event.key); } }}><KeyRound size={14} /> Kết nối</button>
            <button id="llm-tab-bindings" type="button" role="tab" aria-controls="llm-panel-bindings" aria-selected={tab === 'bindings'} tabIndex={tab === 'bindings' ? 0 : -1} className={tab === 'bindings' ? 'is-active' : ''} onClick={() => setTab('bindings')} onKeyDown={(event) => { if (['ArrowRight', 'ArrowLeft', 'Home', 'End'].includes(event.key)) { event.preventDefault(); moveTab('bindings', event.key); } }}><Waypoints size={14} /> Model theo chức năng</button>
          </div>
          {operationError ? <div className="assistant-error-banner" role="alert">{operationError}</div> : null}
          {connectionsQuery.error || bindingsQuery.error || usageQuery.error ? <StatePanel state="error" title="Không tải được cấu hình Provider" description={String((connectionsQuery.error || bindingsQuery.error || usageQuery.error) instanceof Error ? (connectionsQuery.error || bindingsQuery.error || usageQuery.error as Error).message : 'Kiểm tra kết nối tới API rồi làm mới cấu hình.')} /> : null}
          {tab === 'connections' ? (
            <section id="llm-panel-connections" className="llm-connections-layout" role="tabpanel" aria-labelledby="llm-tab-connections" tabIndex={0} aria-label="Nhà cung cấp AI">
              <aside className="llm-connection-list">
                <div className="llm-list-heading"><h2>Kết nối đã lưu</h2><span className="llm-list-count">{connections.length}</span></div>
                {connectionsQuery.isLoading ? <StatePanel state="loading" title="Đang tải kết nối…" /> : null}
                {connectionsQuery.isSuccess && connections.length === 0 ? <div className="llm-empty-note"><KeyRound size={24} /><strong>Chưa có kết nối</strong><span>Thêm provider để chọn model.</span></div> : null}
                {connections.map((connection) => (
                  <button type="button" key={connection.id} disabled={busy} aria-pressed={selectedId === connection.id && !creating} className={`llm-connection-item${selectedId === connection.id && !creating ? ' is-selected' : ''}`} onClick={() => chooseConnection(connection)}>
                    <ProviderMark provider={connection.provider} />
                    <span className="llm-connection-copy"><strong>{connection.name}</strong><small>{providerName(connection.provider)}</small><code title={connection.model}>{connection.model}</code><StatusBadge tone={connectionHealth(connection).tone}>{connectionHealth(connection).label}</StatusBadge></span>
                  </button>
                ))}
                <button type="button" className="llm-add-connection" disabled={busy} onClick={startNew}><Plus size={14} /> Thêm provider</button>
              </aside>

              <div className="llm-connection-editor">
                {!draft ? <StatePanel state="empty" title="Chọn hoặc thêm kết nối" /> : (
                  <form onSubmit={(event) => { event.preventDefault(); saveMutation.mutate(); }}>
                    <div className="llm-editor-heading"><div className="llm-editor-identity"><ProviderMark provider={draft.provider} /><div><span className="llm-section-kicker">{providerName(draft.provider)}</span><h2>{creating ? 'Thêm provider' : draft.name}</h2></div></div><div className="llm-editor-state">{isDirty ? <StatusBadge tone="warning">Chưa lưu</StatusBadge> : null}{!creating && selected ? <StatusBadge tone={connectionHealth(selected).tone}>{connectionHealth(selected).label}</StatusBadge> : null}</div></div>
                    <fieldset disabled={busy} className="llm-form-section"><legend>Kết nối</legend><div className="llm-form-grid">
                      <div className="integrations-field"><label htmlFor="connection-name">Tên kết nối</label><input id="connection-name" className="select" value={draft.name} onChange={(event) => updateDraft({ name: event.target.value })} maxLength={80} /></div>
                      <div className="integrations-field"><label htmlFor="connection-provider">Provider</label><select id="connection-provider" className="select" value={draft.provider} disabled={!creating} title={!creating ? 'Tạo kết nối mới để đổi provider' : undefined} onChange={(event) => changeProvider(event.target.value as LlmProviderKind)}>{Object.entries(PROVIDERS).map(([id, provider]) => <option key={id} value={id}>{provider.name}{id === 'litellm' ? ' · nâng cao' : ''}</option>)}</select></div>
                      {draft.provider === 'openai_compatible' ? <div className="integrations-field llm-field-wide"><label htmlFor="connection-url">Base URL (bắt buộc)</label><input id="connection-url" className="select mono" type="url" required value={draft.base_url ?? ''} onChange={(event) => updateDraft({ base_url: event.target.value })} placeholder="https://gateway.example/v1" /></div> : null}
                    </div></fieldset>
                    <fieldset disabled={busy} className="llm-form-section"><legend>API key</legend>
                      <div className="integrations-field"><label className="llm-visually-hidden" htmlFor="connection-key">API key</label><div className="llm-key-input"><input id="connection-key" className="select mono" type={showKey ? 'text' : 'password'} value={draft.api_key} onChange={(event) => updateDraft({ api_key: event.target.value, clear_api_key: false })} autoComplete="new-password" placeholder={selected?.api_key_configured && !creating ? `Đã lưu ${selected.api_key_hint ?? 'API key'} · để trống để giữ` : PROVIDERS[draft.provider].keyPlaceholder} /><button type="button" className="button button-icon" aria-label={showKey ? 'Ẩn API key' : 'Hiện API key'} onClick={() => setShowKey((visible) => !visible)}>{showKey ? <EyeOff size={14} /> : <Eye size={14} />}</button></div>{selected?.api_key_configured && !creating ? <label className="llm-check"><input type="checkbox" checked={draft.clear_api_key} onChange={(event) => updateDraft({ clear_api_key: event.target.checked, api_key: '' })} /> Xoá key đã lưu</label> : draft.provider === 'openrouter' ? <a className="llm-provider-link" href="https://openrouter.ai/settings/keys" target="_blank" rel="noreferrer">Tạo API key OpenRouter ↗</a> : null}</div>
                    </fieldset>
                    <fieldset disabled={busy} className="llm-form-section"><legend>Model</legend>
                      <div className="llm-catalog-toolbar"><div className="llm-model-search"><Search size={14} aria-hidden="true" /><input className="select" aria-label="Tìm model" placeholder="Tìm theo tên hoặc model ID" value={modelSearch} onChange={(event) => setModelSearch(event.target.value)} /></div><button type="button" className="button" disabled={busy || draft.provider === 'litellm' || draft.clear_api_key || (!draft.api_key.trim() && !selected?.api_key_configured) || (draft.provider === 'openai_compatible' && !draft.base_url?.trim())} onClick={() => modelsMutation.mutate()}><ListRestart size={13} />{modelsMutation.isPending ? 'Đang lấy…' : 'Lấy danh sách'}</button></div>
                      <div className="integrations-field"><label htmlFor="connection-model">Model mặc định <span className="llm-catalog-count">{chatModels.length} model</span></label><select id="connection-model" className="select" value={modelIsListed ? draft.model : '__custom__'} onChange={(event) => updateDraft({ model: event.target.value === '__custom__' ? draft.model : event.target.value })}><option value="__custom__">Nhập model ID…</option>{modelIsListed && !filteredModels.some((model) => model.id === draft.model) ? <option value={draft.model}>{chatModels.find((model) => model.id === draft.model)?.name} · {draft.model}</option> : null}{filteredModels.map((model) => <option key={model.id} value={model.id}>{model.name} · {model.id}</option>)}</select>{modelSearch && !filteredModels.length ? <span className="llm-field-hint" role="status">Không tìm thấy model phù hợp.</span> : null}<input aria-label="Model ID" className="select mono" value={draft.model} onChange={(event) => updateDraft({ model: event.target.value })} placeholder={draft.provider === 'openrouter' ? 'vendor/model' : PROVIDERS[draft.provider].model || 'provider/model'} /></div>
                    </fieldset>
                    <details className="llm-advanced"><summary>Nâng cao <ChevronDown size={14} /></summary><fieldset disabled={busy} className="llm-form-grid"><legend className="llm-visually-hidden">Cấu hình nâng cao</legend>
                      {draft.provider === 'openrouter' || draft.provider === 'litellm' ? <div className="integrations-field llm-field-wide"><label htmlFor="connection-url">Base URL (tuỳ chọn)</label><input id="connection-url" className="select mono" type="url" value={draft.base_url ?? ''} onChange={(event) => updateDraft({ base_url: event.target.value })} placeholder={PROVIDERS[draft.provider].baseUrl ?? 'https://gateway.example/v1'} /></div> : null}
                      <div className="integrations-field llm-timeout"><label htmlFor="connection-timeout">Timeout (giây)</label><input id="connection-timeout" className="select" type="number" min={1} max={600} value={draft.timeout_seconds} onChange={(event) => updateDraft({ timeout_seconds: Number(event.target.value) })} /></div>
                    </fieldset></details>
                    {currentTest ? <div className={`llm-test-result ${currentTest.ok ? 'is-ok' : 'is-failed'}`} role={currentTest.ok ? 'status' : 'alert'}>{currentTest.ok ? <><CheckCircle2 size={16} /><span>Kết nối thành công · <code>{draft.model}</code> · {currentTest.latency_ms} ms</span></> : <><CircleAlert size={16} /><span><strong>Kiểm tra thất bại</strong><span>{currentTest.error}</span></span></>}</div> : null}
                    <div className="llm-editor-actions"><button type="submit" className="button button-primary" disabled={busy || !draft.name.trim() || !draft.model.trim() || (creating && !draft.api_key.trim()) || (!creating && !isDirty) || (draft.provider === 'openai_compatible' && !draft.base_url?.trim())}><Save size={14} />{saveMutation.isPending ? 'Đang lưu…' : creating ? 'Lưu kết nối' : 'Lưu thay đổi'}</button><button type="button" className="button" disabled={busy || draft.clear_api_key || !draft.model.trim() || (!draft.api_key.trim() && !selected?.api_key_configured) || (draft.provider === 'openai_compatible' && !draft.base_url?.trim())} onClick={() => testMutation.mutate()}><Activity size={14} />{testMutation.isPending ? 'Đang kiểm tra…' : 'Kiểm tra kết nối'}</button>{isDirty ? <button type="button" className="button button-ghost" disabled={busy} onClick={() => { setDraft(selected ? draftFrom(selected) : blankDraft(draft.provider)); setRemoteModels(null); setModelSearch(''); setTestResult(null); setOperationError(null); }}><X size={13} /> Bỏ thay đổi</button> : null}{selected ? <button type="button" className="button button-ghost llm-toggle-connection" disabled={busy || isDirty} onClick={() => enabledMutation.mutate({ connection: selected, enabled: !selected.enabled })}>{enabledMutation.isPending ? 'Đang cập nhật…' : selected.enabled ? 'Tắt kết nối' : 'Bật kết nối'}</button> : null}</div>
                  </form>
                )}
              </div>
            </section>
          ) : (
            <section id="llm-panel-bindings" className="llm-routing-workspace" role="tabpanel" aria-labelledby="llm-tab-bindings" tabIndex={0} aria-label="Model theo chức năng">
              {bindingsQuery.isLoading ? <StatePanel state="loading" title="Đang tải cấu hình…" /> : null}
              <div className="llm-binding-table">
                {bindingRows.map((binding) => <BindingRow
                  key={binding.purpose}
                  binding={binding}
                  connections={connections}
                  selection={bindingDrafts[binding.purpose] ?? null}
                  consumer={consumerByPurpose[binding.purpose]}
                  pending={bindingMutation.isPending && bindingMutation.variables?.purpose === binding.purpose}
                  onSelection={(selection) => updateBindingDraft(binding.purpose, selection)}
                  onSave={() => bindingMutation.mutate({ purpose: binding.purpose, selection: bindingDrafts[binding.purpose] ?? null, revision: binding.revision })}
                />)}
              </div>
              {recentExecutions.length ? <div className="llm-consumer-list"><span className="llm-section-kicker">Gần đây</span>{recentExecutions.map((consumer) => <div className="llm-consumer-row" key={consumer.id}><span><strong>{consumer.id === 'assistant_chat' ? 'Trợ lý AI' : consumer.id === 'session_title' ? 'Tiêu đề cuộc chat' : consumer.id === 'rca' ? 'RCA' : consumer.id === 'rca_investigator' ? 'Investigator' : 'Remediation'}</strong><small><ModelExecutionInfo execution={consumer.last_execution} compact /></small></span></div>)}</div> : null}
            </section>
          )}
    </div>
  );
};

interface BindingRowProps {
  binding: LlmBinding;
  connections: LlmConnection[];
  selection: LlmSelection | null;
  consumer?: { availability: string; last_execution?: import('./types').LlmExecutionSnapshot | null };
  pending: boolean;
  onSelection: (selection: LlmSelection | null) => void;
  onSave: () => void;
}

const BindingRow: React.FC<BindingRowProps> = ({ binding, connections, selection, consumer, pending, onSelection, onSave }) => {
  const purposeLabel: Record<LlmBindingPurpose, string> = {
    default: 'Mặc định hệ thống', assistant: 'Trợ lý AI', rca: 'RCA', agent: 'Agent',
  };
  const profile = connections.find((connection) => connection.id === selection?.connection_id);
  const models = profile && profile.model_catalog?.connection_revision === profile.revision
    ? profile.model_catalog.items.filter((model) => model.kind === 'chat') : [];
  const changed = !sameSelection(selection, binding.selection);
  const chooseProfile = (id: string) => {
    if (!id) { onSelection(null); return; }
    const connection = connections.find((item) => item.id === id);
    if (connection) onSelection({ connection_id: id, model: null });
  };
  return (
    <article className="llm-binding-row">
      <div className="llm-binding-purpose"><span className="llm-binding-icon"><Waypoints size={16} /></span><div><h3 title={binding.purpose === 'rca' ? 'Áp dụng cả cho các agent trong RCA' : undefined}>{purposeLabel[binding.purpose]}</h3><small>{binding.purpose === 'default' ? 'Cấu hình dùng chung' : binding.purpose === 'assistant' ? 'Mặc định cho cuộc chat mới' : binding.purpose === 'rca' ? 'Phân tích & agent trong RCA' : 'Agent độc lập'}</small></div></div>
      <div className="llm-binding-controls">
        <label><span>Kết nối</span><select className="select" value={selection?.connection_id ?? ''} onChange={(event) => chooseProfile(event.target.value)}><option value="">{binding.purpose === 'default' ? 'Kế thừa cấu hình cũ / môi trường' : 'Kế thừa mặc định'}</option>{connections.filter((connection) => connection.enabled).map((connection) => <option key={connection.id} value={connection.id}>{connection.name} · {providerName(connection.provider)}</option>)}</select></label>
        <label><span>Model</span><select className="select" disabled={!profile} value={selection?.model ?? ''} onChange={(event) => onSelection(profile ? { connection_id: profile.id, model: event.target.value || null } : null)}><option value="">Dùng model mặc định · {profile?.model ?? '—'}</option>{models.map((model) => <option key={model.id} value={model.id}>{model.name} · {model.id}</option>)}</select></label>
        <button type="button" className="button button-primary" disabled={!changed || pending} onClick={onSave}><Save size={13} />{pending ? 'Đang lưu…' : 'Lưu'}</button>
      </div>
      <div className="llm-binding-status">{changed ? <StatusBadge tone="warning">Chưa lưu</StatusBadge> : null}{selection && profile ? <>{!changed ? <StatusBadge tone="success">Đã cấu hình</StatusBadge> : null}<span>{providerName(profile.provider)} · {profile.name} · <code>{selection.model ?? profile.model}</code></span></> : <><StatusBadge tone="neutral">Kế thừa</StatusBadge><span>{binding.purpose === 'default' ? `${binding.connection_name ?? 'Chưa cấu hình'} · ${binding.effective_model ?? 'chưa có model'}` : `Mặc định hệ thống · ${binding.connection_name ?? 'chưa cấu hình'} · ${binding.effective_model ?? 'chưa có model'}`}</span></>}{binding.purpose === 'agent' && consumer?.availability === 'unregistered' ? <span className="llm-unregistered">Chưa có agent độc lập</span> : null}</div>
      {consumer?.last_execution ? <div className="llm-binding-execution"><span>Lần gọi gần nhất</span><ModelExecutionInfo execution={consumer.last_execution} compact /></div> : null}
    </article>
  );
};

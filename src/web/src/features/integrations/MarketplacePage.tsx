import React, { useEffect, useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { AlertTriangle, CheckCircle2, KeyRound, PlugZap, RotateCw, ShieldCheck } from 'lucide-react';
import {
  createIntegrationConnection,
  fetchIntegrationCatalog,
  getIntegrationsAdminToken,
  installIntegration,
  listIntegrationAuditEvents,
  listIntegrationBindings,
  listIntegrationConnections,
  listIntegrationHealth,
  makeIntegrationIdempotencyKey,
  setIntegrationBinding,
  setIntegrationsAdminToken,
  testIntegrationConnection,
} from '../../api/integrations';
import {
  IntegrationCatalogEntry,
  IntegrationConnection,
  IntegrationHealth,
  ProviderCapability,
} from '../../api/types';

const capabilityLabels: Record<ProviderCapability, string> = {
  'health.check': 'Health check',
  'metrics.query_range': 'Metrics',
  'logs.query_range': 'Logs',
  'notify.telegram.send': 'Telegram',
  'notify.oncall.send': 'On-call',
};

const healthTone = (status: IntegrationHealth['status']) => {
  if (status === 'healthy') return 'success';
  if (status === 'disabled') return 'warning';
  return 'danger';
};

const schemaProperties = (entry?: IntegrationCatalogEntry) => {
  const properties = entry?.configuration_schema?.properties;
  return properties && typeof properties === 'object' ? properties as Record<string, { title?: string; type?: string; description?: string }> : {};
};

export const MarketplacePage: React.FC = () => {
  const queryClient = useQueryClient();
  const [adminToken, setAdminToken] = useState(getIntegrationsAdminToken());
  const [tokenSaved, setTokenSaved] = useState(false);
  const [selectedProviderId, setSelectedProviderId] = useState('');
  const [connectionId, setConnectionId] = useState('');
  const [displayName, setDisplayName] = useState('');
  const [parameters, setParameters] = useState<Record<string, string>>({});
  const [installError, setInstallError] = useState<string | null>(null);
  const [connectionError, setConnectionError] = useState<string | null>(null);
  const [operationId, setOperationId] = useState<string | null>(null);

  const catalogQuery = useQuery({ queryKey: ['integrations', 'catalog'], queryFn: fetchIntegrationCatalog });
  const healthQuery = useQuery({ queryKey: ['integrations', 'health'], queryFn: listIntegrationHealth });
  const connectionsQuery = useQuery({ queryKey: ['integrations', 'connections'], queryFn: listIntegrationConnections });
  const bindingsQuery = useQuery({ queryKey: ['integrations', 'bindings'], queryFn: listIntegrationBindings });
  const auditQuery = useQuery({ queryKey: ['integrations', 'audit'], queryFn: () => listIntegrationAuditEvents(20) });

  const catalog = catalogQuery.data?.items ?? [];
  const connections = connectionsQuery.data?.items ?? [];
  const selectedProvider = catalog.find((entry) => entry.provider_id === selectedProviderId) ?? catalog[0];
  const properties = useMemo(() => schemaProperties(selectedProvider), [selectedProvider]);

  useEffect(() => {
    if (!selectedProviderId && selectedProvider) setSelectedProviderId(selectedProvider.provider_id);
  }, [selectedProvider, selectedProviderId]);

  useEffect(() => {
    setParameters((current) => Object.fromEntries(Object.keys(properties).map((key) => [key, current[key] ?? ''])));
  }, [properties]);

  const installMutation = useMutation({
    mutationFn: (entry: IntegrationCatalogEntry) => installIntegration(
      entry.provider_id,
      entry.version,
      makeIntegrationIdempotencyKey(`install-${entry.provider_id}`),
    ),
    onSuccess: (accepted) => {
      setInstallError(null);
      setOperationId(accepted.operation_id);
      queryClient.invalidateQueries({ queryKey: ['integrations'] });
    },
    onError: (error: Error) => setInstallError(error.message),
  });

  const connectionMutation = useMutation({
    mutationFn: () => createIntegrationConnection({
      connection_id: connectionId.trim(),
      provider_id: selectedProvider?.provider_id ?? selectedProviderId,
      display_name: displayName.trim(),
      parameters: Object.fromEntries(Object.entries(parameters).filter(([, value]) => value.trim())),
    }),
    onSuccess: () => {
      setConnectionError(null);
      setConnectionId('');
      setDisplayName('');
      queryClient.invalidateQueries({ queryKey: ['integrations', 'connections'] });
    },
    onError: (error: Error) => setConnectionError(error.message),
  });

  const testMutation = useMutation({
    mutationFn: (connection: IntegrationConnection) => testIntegrationConnection(
      connection.connection_id,
      makeIntegrationIdempotencyKey(`test-${connection.connection_id}`),
    ),
    onSuccess: (accepted) => setOperationId(accepted.operation_id),
    onError: (error: Error) => setConnectionError(error.message),
  });

  const bindingMutation = useMutation({
    mutationFn: ({ capability, id }: { capability: ProviderCapability; id: string }) => setIntegrationBinding(capability, id),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['integrations', 'bindings'] }),
    onError: (error: Error) => setConnectionError(error.message),
  });

  const saveToken = () => {
    setIntegrationsAdminToken(adminToken);
    setTokenSaved(true);
    queryClient.invalidateQueries({ queryKey: ['integrations'] });
    window.setTimeout(() => setTokenSaved(false), 1800);
  };

  const loading = catalogQuery.isLoading || healthQuery.isLoading || connectionsQuery.isLoading;
  const fetchError = catalogQuery.error || healthQuery.error || connectionsQuery.error;
  const health = healthQuery.data;

  return (
    <div className="integration-workspace">
      <section className="triage-strip" aria-labelledby="integration-title">
        <div className="triage-lead">
          <p className="eyebrow">Signed provider catalogue</p>
          <h2 id="integration-title">Integration marketplace</h2>
          <p>Quản lý provider, connection và default binding cho RCA và notification trong một workspace.</p>
        </div>
        <div className="metric" data-tone={health ? healthTone(health.status) : 'info'}>
          <span className="metric-label">Control plane</span>
          <strong className="metric-value">{health ? health.status[0].toUpperCase() + health.status.slice(1) : '—'}</strong>
        </div>
        <div className="metric" data-tone="warning">
          <span className="metric-label">Queued ops</span>
          <strong className="metric-value">{health?.queued_operations ?? '—'}</strong>
        </div>
        <div className="metric" data-tone="success">
          <span className="metric-label">Connections</span>
          <strong className="metric-value">{health?.enabled_connections ?? '—'}</strong>
        </div>
      </section>

      <section className="data-panel integration-admin-panel" aria-label="Integration administration">
        <div className="toolbar">
          <div>
            <p className="eyebrow">Workspace administration</p>
            <h3>Admin access</h3>
          </div>
          <span className="badge badge-square" data-tone="info"><KeyRound size={13} /> Token only</span>
        </div>
        <div className="integration-admin-form">
          <label htmlFor="integration-admin-token">Integration admin token</label>
          <input id="integration-admin-token" className="select" type="password" value={adminToken} onChange={(event) => setAdminToken(event.target.value)} placeholder="Bearer token lưu trong browser" />
          <button className="button button-primary" onClick={saveToken}>{tokenSaved ? <CheckCircle2 size={14} /> : <ShieldCheck size={14} />}{tokenSaved ? 'Saved' : 'Save token'}</button>
        </div>
      </section>

      {operationId && <div className="notice" role="status"><div className="notice-copy"><CheckCircle2 size={16} /><span>Operation accepted: <code className="mono">{operationId}</code></span></div></div>}
      {fetchError && <div className="error-panel" role="alert"><AlertTriangle size={18} /><span>Không tải được integration control plane: {(fetchError as Error).message}</span></div>}
      {installError && <div className="error-panel" role="alert"><AlertTriangle size={18} /><span>Install failed: {installError}</span></div>}

      <section className="data-panel" aria-labelledby="catalog-title">
        <div className="toolbar"><div><p className="eyebrow">Allow-list only</p><h3 id="catalog-title">Provider catalogue</h3></div><span className="subtle">{catalogQuery.data?.total ?? 0} entries</span></div>
        {loading ? <div className="state-panel"><RotateCw size={22} className="is-spinning" /><strong>Loading provider catalogue…</strong><p>Đang kiểm tra signed catalogue và provider health.</p></div> : catalog.length === 0 ? <div className="state-panel"><PlugZap size={22} /><strong>Catalogue empty</strong><p>Chưa có provider nào được allow-list trong workspace này.</p></div> : (
          <div className="integration-catalog-list">
            {catalog.map((entry) => (
              <article className="integration-catalog-row" key={`${entry.provider_id}-${entry.version}`}>
                <div className="integration-provider-icon"><PlugZap size={18} /></div>
                <div className="integration-provider-copy"><h4>{entry.display_name}</h4><p><span className="mono">{entry.provider_id}</span> · v{entry.version} · protocol {entry.protocol_version}</p><div className="integration-capabilities">{entry.capabilities.map((capability) => <span className="badge badge-square" key={capability}>{capabilityLabels[capability] ?? capability}</span>)}</div></div>
                <div className="integration-provider-meta"><span className="subtle">{entry.artifact_digest.slice(0, 20)}…</span><button className="button button-primary" aria-label={`Install ${entry.display_name}`} onClick={() => installMutation.mutate(entry)} disabled={installMutation.isPending}>{installMutation.isPending && installMutation.variables?.provider_id === entry.provider_id ? <RotateCw size={14} className="is-spinning" /> : <PlugZap size={14} />}Install</button></div>
              </article>
            ))}
          </div>
        )}
      </section>

      <div className="integration-two-column">
        <section className="data-panel" aria-labelledby="connections-title">
          <div className="toolbar"><div><p className="eyebrow">Encrypted at rest</p><h3 id="connections-title">Connections</h3></div><span className="subtle">{connections.length} configured</span></div>
          {connections.length === 0 ? <div className="state-panel"><PlugZap size={20} /><strong>No connections configured yet.</strong><p>Tạo connection từ JSON Schema của provider rồi test trước khi bind.</p></div> : <div className="integration-connection-list">{connections.map((connection) => <div className="integration-connection-row" key={connection.connection_id}><div><strong>{connection.display_name}</strong><span className="subtle mono">{connection.connection_id}</span></div><span className="badge badge-square" data-tone={connection.enabled ? 'success' : 'warning'}>{connection.enabled ? connection.status : 'DISABLED'}</span><button className="button button-ghost" onClick={() => testMutation.mutate(connection)} disabled={testMutation.isPending}>Test</button></div>)}</div>}
          {connectionError && <div className="error-panel" role="alert"><AlertTriangle size={16} /><span>{connectionError}</span></div>}
        </section>

        <section className="data-panel" aria-labelledby="connection-form-title">
          <div className="toolbar"><div><p className="eyebrow">Schema-driven</p><h3 id="connection-form-title">New connection</h3></div></div>
          <form className="integration-connection-form" onSubmit={(event) => { event.preventDefault(); connectionMutation.mutate(); }}>
            <label>Provider<select className="select" value={selectedProvider?.provider_id ?? ''} onChange={(event) => setSelectedProviderId(event.target.value)}>{catalog.map((entry) => <option value={entry.provider_id} key={entry.provider_id}>{entry.display_name}</option>)}</select></label>
            <label>Connection key<input className="select" required value={connectionId} onChange={(event) => setConnectionId(event.target.value)} placeholder="prometheus-prod" /></label>
            <label>Display name<input className="select" required value={displayName} onChange={(event) => setDisplayName(event.target.value)} placeholder="Prometheus production" /></label>
            {Object.entries(properties).map(([key, schema]) => <label key={key}>{schema.title ?? key}<input className="select" type={selectedProvider?.secret_fields.includes(key) ? 'password' : 'text'} value={parameters[key] ?? ''} onChange={(event) => setParameters((current) => ({ ...current, [key]: event.target.value }))} placeholder={schema.description ?? key} disabled={selectedProvider?.secret_fields.includes(key)} />{selectedProvider?.secret_fields.includes(key) && <small className="subtle">Secret fields are provisioned through the encrypted connection flow.</small>}</label>)}
            <button className="button button-primary" type="submit" disabled={connectionMutation.isPending || !selectedProvider}>{connectionMutation.isPending ? 'Saving…' : 'Create connection'}</button>
          </form>
        </section>
      </div>

      <section className="data-panel" aria-labelledby="bindings-title">
        <div className="toolbar"><div><p className="eyebrow">Gateway routing</p><h3 id="bindings-title">Default bindings</h3></div></div>
        <div className="integration-bindings-list">{(['metrics.query_range', 'logs.query_range', 'notify.telegram.send', 'notify.oncall.send'] as ProviderCapability[]).map((capability) => { const binding = bindingsQuery.data?.items.find((item) => item.capability === capability); return <div className="integration-binding-row" key={capability}><span className="mono">{capability}</span><span>{binding?.connection_id ?? 'Not configured'}</span><select className="select" aria-label={`Bind ${capability}`} value={binding?.connection_id ?? ''} onChange={(event) => event.target.value && bindingMutation.mutate({ capability, id: event.target.value })}><option value="">Select connection</option>{connections.filter((connection) => connection.enabled).map((connection) => <option value={connection.connection_id} key={connection.connection_id}>{connection.display_name}</option>)}</select></div>; })}</div>
      </section>

      <section className="data-panel" aria-labelledby="audit-title">
        <div className="toolbar"><div><p className="eyebrow">Traceability</p><h3 id="audit-title">Recent audit events</h3></div><span className="subtle">{auditQuery.data?.total ?? 0} events</span></div>
        {auditQuery.data?.items.length ? <div className="table-scroll"><table className="incident-table integration-audit-table"><thead><tr><th>Action</th><th>Resource</th><th>Outcome</th><th>Actor</th><th>Created</th></tr></thead><tbody>{auditQuery.data.items.map((event) => <tr key={event.event_id}><td className="mono">{event.action}</td><td>{event.resource_type} · <span className="mono">{event.resource_id}</span></td><td><span className="badge badge-square" data-tone={event.outcome === 'SUCCEEDED' ? 'success' : event.outcome === 'FAILED' ? 'danger' : 'info'}>{event.outcome}</span></td><td>{event.actor}</td><td>{new Date(event.created_at).toLocaleString()}</td></tr>)}</tbody></table></div> : <div className="state-panel"><span>Chưa có audit event.</span></div>}
      </section>
    </div>
  );
};

import React, { useEffect, useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { CheckCircle2, PlugZap, RotateCw, ShieldCheck } from 'lucide-react';
import { PageHeader } from '../../components/PageHeader';
import { StatePanel } from '../../components/StatePanel';
import { StatusBadge, type StatusBadgeTone } from '../../components/StatusBadge';
import { StatusSummary } from '../../components/StatusSummary';
import { Toolbar } from '../../components/Toolbar';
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
  IntegrationErrorCategory,
  IntegrationHealth,
  ProviderCapability,
} from '../../api/types';
import './integrations.css';

const BINDABLE_CAPABILITIES: ProviderCapability[] = [
  'metrics.query_range',
  'logs.query_range',
  'notify.telegram.send',
  'notify.oncall.send',
];

const CATEGORY_LABEL: Record<IntegrationErrorCategory, string> = {
  configuration: 'Lỗi cấu hình',
  authorization: 'Lỗi xác thực',
  reachability: 'Lỗi kết nối',
  upstream_availability: 'Upstream không khả dụng',
  unknown: 'Không xác định được loại lỗi',
};

const CODE_CATEGORY: Record<string, Exclude<IntegrationErrorCategory, 'unknown'>> = {
  invalid_config: 'configuration',
  protocol_mismatch: 'configuration',
  not_installed: 'configuration',
  auth_failed: 'authorization',
  timeout: 'reachability',
  unavailable: 'upstream_availability',
  dependency_failed: 'upstream_availability',
  rate_limited: 'upstream_availability',
};

const KNOWN_AUTHORIZATION_MESSAGES = new Set([
  'invalid integrations admin token',
  'missing or invalid authorization header',
  'authentication failed',
]);

const SENSITIVE_FIELD = /(?:authorization|api[-_]?key|cookie|credential|password|secret|token)/i;

type SchemaProperty = { title?: string; type?: string; description?: string };

type ClassifiedFailure = {
  category: IntegrationErrorCategory;
  label: string;
  description: string;
};

function schemaProperties(entry?: IntegrationCatalogEntry) {
  const properties = entry?.configuration_schema?.properties;
  return properties && typeof properties === 'object'
    ? (properties as Record<string, SchemaProperty>)
    : {};
}

function isSecretField(entry: IntegrationCatalogEntry | undefined, key: string) {
  return Boolean(entry?.secret_fields.includes(key) || SENSITIVE_FIELD.test(key));
}

function sanitizeErrorMessage(message: string) {
  if (!message || /raw-secret/i.test(message)) return '';
  return message.slice(0, 280);
}

function categoryFromHttpStatus(status: number): Exclude<IntegrationErrorCategory, 'unknown'> | null {
  if (status === 401 || status === 403) return 'authorization';
  if (status === 400 || status === 422) return 'configuration';
  if (status === 408) return 'reachability';
  if (status === 502 || status === 503 || status === 504) return 'upstream_availability';
  return null;
}

function classifyIntegrationFailure(input: {
  code?: string | null;
  message?: string | null;
  status?: number | null;
}): ClassifiedFailure {
  const code = input.code?.trim().toLowerCase() ?? '';
  const message = input.message?.trim() ?? '';
  const lower = message.toLowerCase();
  const fromCode = code ? CODE_CATEGORY[code] : undefined;
  const fromStatus = input.status != null ? categoryFromHttpStatus(input.status) : null;
  let fromMessage: Exclude<IntegrationErrorCategory, 'unknown'> | null = null;
  if (CODE_CATEGORY[lower]) {
    fromMessage = CODE_CATEGORY[lower];
  } else if (KNOWN_AUTHORIZATION_MESSAGES.has(lower) || lower.includes('errors.aiops.dev/unauthorized')) {
    fromMessage = 'authorization';
  } else {
    const httpMatch = lower.match(/^(\d{3})\b/);
    if (httpMatch) fromMessage = categoryFromHttpStatus(Number(httpMatch[1]));
  }
  const category = fromCode ?? fromStatus ?? fromMessage ?? 'unknown';
  const safeMessage = sanitizeErrorMessage(message);
  return {
    category,
    label: CATEGORY_LABEL[category],
    description: safeMessage,
  };
}

function classifyError(error: unknown): ClassifiedFailure {
  return classifyIntegrationFailure({ message: error instanceof Error ? error.message : String(error ?? '') });
}

function planeStatusLabel(status: string) {
  if (status === 'healthy') return 'Khỏe mạnh';
  if (status === 'degraded') return 'Suy giảm';
  if (status === 'disabled') return 'Tắt';
  return status;
}

function planeStatusTone(status: IntegrationHealth['status']): StatusBadgeTone {
  if (status === 'healthy') return 'success';
  if (status === 'disabled') return 'warning';
  return 'danger';
}

function connectionStatus(connection: IntegrationConnection): { label: string; tone: StatusBadgeTone } {
  if (!connection.enabled || connection.status.toUpperCase() === 'DISABLED') {
    return { label: 'Tắt', tone: 'warning' };
  }
  const status = connection.status.toUpperCase();
  if (status === 'HEALTHY') return { label: 'Khỏe mạnh', tone: 'success' };
  if (status === 'UNHEALTHY') return { label: 'Không khỏe', tone: 'danger' };
  if (status === 'UNKNOWN') return { label: 'Chưa kiểm tra', tone: 'info' };
  return { label: connection.status, tone: 'neutral' };
}

function connectionFailure(connection: IntegrationConnection): ClassifiedFailure | null {
  if (connection.status.toUpperCase() !== 'UNHEALTHY') return null;
  return classifyIntegrationFailure({
    code: connection.last_error_code,
    message: connection.last_error_message,
  });
}

function formatTimestamp(value: string | null) {
  if (!value) return 'Chưa kiểm tra';
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? value : parsed.toLocaleString();
}

function failureCopy(failure: ClassifiedFailure) {
  return failure.description ? `${failure.label}. ${failure.description}` : failure.label;
}

export const MarketplacePage: React.FC = () => {
  const queryClient = useQueryClient();
  const [adminToken, setAdminToken] = useState(getIntegrationsAdminToken());
  const [savedAdminToken, setSavedAdminToken] = useState(adminToken);
  const [tokenSaved, setTokenSaved] = useState(false);
  const [selectedProviderId, setSelectedProviderId] = useState('');
  const [selectedConnectionId, setSelectedConnectionId] = useState('');
  const [connectionId, setConnectionId] = useState('');
  const [displayName, setDisplayName] = useState('');
  const [parameters, setParameters] = useState<Record<string, string>>({});
  const [installError, setInstallError] = useState<ClassifiedFailure | null>(null);
  const [connectionError, setConnectionError] = useState<ClassifiedFailure | null>(null);
  const [operationId, setOperationId] = useState<string | null>(null);

  const hasAdminToken = Boolean(savedAdminToken.trim());
  const catalogQuery = useQuery({ queryKey: ['integrations', 'catalog'], queryFn: fetchIntegrationCatalog, enabled: hasAdminToken });
  const healthQuery = useQuery({ queryKey: ['integrations', 'health'], queryFn: listIntegrationHealth, enabled: hasAdminToken });
  const connectionsQuery = useQuery({ queryKey: ['integrations', 'connections'], queryFn: listIntegrationConnections, enabled: hasAdminToken });
  const bindingsQuery = useQuery({ queryKey: ['integrations', 'bindings'], queryFn: listIntegrationBindings, enabled: hasAdminToken });
  const auditQuery = useQuery({ queryKey: ['integrations', 'audit'], queryFn: () => listIntegrationAuditEvents(20), enabled: hasAdminToken });

  const catalog = catalogQuery.data?.items ?? [];
  const connections = connectionsQuery.data?.items ?? [];
  const selectedProvider = catalog.find((entry) => entry.provider_id === selectedProviderId) ?? catalog[0];
  const selectedConnection = connections.find((item) => item.connection_id === selectedConnectionId);
  const properties = useMemo(() => schemaProperties(selectedProvider), [selectedProvider]);

  useEffect(() => {
    if (!selectedProviderId && selectedProvider) setSelectedProviderId(selectedProvider.provider_id);
  }, [selectedProvider, selectedProviderId]);

  useEffect(() => {
    setParameters((current) => Object.fromEntries(Object.keys(properties).map((key) => [key, current[key] ?? ''])));
  }, [properties]);

  const installMutation = useMutation({
    mutationFn: (entry: IntegrationCatalogEntry) =>
      installIntegration(entry.provider_id, entry.version, makeIntegrationIdempotencyKey(`install-${entry.provider_id}`)),
    onSuccess: (accepted) => {
      setInstallError(null);
      setOperationId(accepted.operation_id);
      queryClient.invalidateQueries({ queryKey: ['integrations'] });
    },
    onError: (error: Error) => setInstallError(classifyError(error)),
  });

  const connectionMutation = useMutation({
    mutationFn: () =>
      createIntegrationConnection({
        connection_id: connectionId.trim(),
        provider_id: selectedProvider?.provider_id ?? selectedProviderId,
        display_name: displayName.trim(),
        parameters: Object.fromEntries(
          Object.entries(parameters).filter(
            ([key, value]) => value.trim() && !isSecretField(selectedProvider, key),
          ),
        ),
      }),
    onSuccess: () => {
      setConnectionError(null);
      setConnectionId('');
      setDisplayName('');
      setParameters(Object.fromEntries(Object.keys(properties).map((key) => [key, ''])));
      queryClient.invalidateQueries({ queryKey: ['integrations', 'connections'] });
    },
    onError: (error: Error) => setConnectionError(classifyError(error)),
  });

  const testMutation = useMutation({
    mutationFn: (connection: IntegrationConnection) =>
      testIntegrationConnection(connection.connection_id, makeIntegrationIdempotencyKey(`test-${connection.connection_id}`)),
    onSuccess: (accepted) => {
      setConnectionError(null);
      setOperationId(accepted.operation_id);
    },
    onError: (error: Error) => setConnectionError(classifyError(error)),
  });

  const bindingMutation = useMutation({
    mutationFn: ({ capability, id }: { capability: ProviderCapability; id: string }) => setIntegrationBinding(capability, id),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['integrations', 'bindings'] }),
    onError: (error: Error) => setConnectionError(classifyError(error)),
  });

  const saveToken = () => {
    setIntegrationsAdminToken(adminToken);
    setSavedAdminToken(adminToken.trim());
    setTokenSaved(true);
    queryClient.invalidateQueries({ queryKey: ['integrations'] });
    window.setTimeout(() => setTokenSaved(false), 1800);
  };

  const refreshAll = () => {
    if (!hasAdminToken) return;
    void catalogQuery.refetch();
    void healthQuery.refetch();
    void connectionsQuery.refetch();
    void bindingsQuery.refetch();
    void auditQuery.refetch();
  };

  const loading = catalogQuery.isLoading || healthQuery.isLoading || connectionsQuery.isLoading;
  const fetchError = catalogQuery.error || healthQuery.error || connectionsQuery.error;
  const fetchFailure = fetchError ? classifyError(fetchError) : null;
  const health = healthQuery.data;
  const isRefreshing =
    catalogQuery.isFetching || healthQuery.isFetching || connectionsQuery.isFetching;

  const configureConnection = (connection: IntegrationConnection) => {
    const provider = catalog.find((entry) => entry.provider_id === connection.provider_id);
    setSelectedConnectionId(connection.connection_id);
    setSelectedProviderId(connection.provider_id);
    setParameters((current) =>
      Object.fromEntries(
        Object.keys({ ...current, ...schemaProperties(provider) }).map((key) => [
          key,
          isSecretField(provider, key) ? '' : (current[key] ?? ''),
        ]),
      ),
    );
  };

  return (
    <div className="integrations-page">
      <PageHeader
        eyebrow="Hệ thống"
        title="Integrations"
        description="Theo dõi sức khỏe connection, cấu hình provider đã allow-list, và gán binding mặc định cho RCA cùng thông báo."
        actions={
          <button
            type="button"
            className="button button-icon"
            onClick={refreshAll}
            disabled={isRefreshing || !hasAdminToken}
            aria-label="Làm mới integrations"
          >
            <RotateCw size={15} className={isRefreshing ? 'is-spinning' : ''} />
          </button>
        }
      />

      <section aria-label="Tóm tắt integrations">
        <StatusSummary
          items={[
            {
              label: 'Mặt phẳng điều khiển',
              value: health ? (
                <StatusBadge tone={planeStatusTone(health.status)}>{planeStatusLabel(health.status)}</StatusBadge>
              ) : (
                '0'
              ),
            },
            { label: 'Thao tác chờ', value: health?.queued_operations ?? 0 },
            { label: 'Connection bật', value: health?.enabled_connections ?? 0 },
            { label: 'Provider đã cài', value: health?.installed_providers ?? 0 },
          ]}
        />
      </section>

      {operationId ? (
        <div className="integrations-notice" role="status" aria-label="Thao tác đã được chấp nhận">
          Thao tác đã được chấp nhận: <code className="mono">{operationId}</code>
        </div>
      ) : null}

      {!hasAdminToken ? (
        <StatePanel
          state="insufficient"
          title="Cần cấu hình token quản trị"
          description="Nhập token quản trị Integration bên dưới rồi lưu để tải dữ liệu control plane."
        />
      ) : null}

      {fetchFailure ? (
        <StatePanel
          state="error"
          title={fetchFailure.label}
          description={fetchFailure.description || fetchFailure.label}
        />
      ) : null}
      {installError ? (
        <StatePanel state="error" title={installError.label} description={installError.description || installError.label} />
      ) : null}
      {connectionError ? (
        <StatePanel
          state="error"
          title={connectionError.label}
          description={connectionError.description || connectionError.label}
        />
      ) : null}

      <section className="integrations-panel" aria-label="Quản trị workspace">
        <Toolbar>
          <div className="integrations-panel-copy">
            <p className="integrations-kicker">Quản trị</p>
            <h2>Token quản trị</h2>
          </div>
        </Toolbar>
        <div className="integrations-form integrations-admin">
          <div className="integrations-field">
            <label htmlFor="integration-admin-token">Token quản trị</label>
            <input
              id="integration-admin-token"
              className="select"
              type="password"
              value={adminToken}
              onChange={(event) => setAdminToken(event.target.value)}
              placeholder="Bearer token lưu trong trình duyệt"
              autoComplete="off"
            />
          </div>
          <button className="button button-primary" type="button" onClick={saveToken}>
            {tokenSaved ? <CheckCircle2 size={14} /> : <ShieldCheck size={14} />}
            {tokenSaved ? 'Đã lưu' : 'Lưu token'}
          </button>
        </div>
      </section>

      <section className="integrations-panel" aria-labelledby="integrations-health-title">
        <Toolbar>
          <div className="integrations-panel-copy">
            <p className="integrations-kicker">Sức khỏe</p>
            <h2 id="integrations-health-title">Kết nối</h2>
            <p>Bảng trạng thái là bề mặt làm việc chính. Catalogue chỉ dùng để thêm connection.</p>
          </div>
          <span className="subtle">{connections.length} connection</span>
        </Toolbar>
        <div className="integrations-table-scroll">
          <table className="integrations-table" aria-label="Trạng thái integrations">
            <thead>
              <tr>
                <th>Tên</th>
                <th>Vai trò</th>
                <th>Trạng thái</th>
                <th>Kiểm tra gần nhất</th>
                <th>Lý do</th>
                <th>Hành động</th>
              </tr>
            </thead>
            <tbody>
              {loading ? (
                <tr className="integrations-empty-row">
                  <td colSpan={6}>Đang tải trạng thái integrations.</td>
                </tr>
              ) : connections.length === 0 ? (
                <tr className="integrations-empty-row">
                  <td colSpan={6}>Chưa có connection nào được cấu hình.</td>
                </tr>
              ) : (
                connections.map((item) => {
                  const provider = catalog.find((entry) => entry.provider_id === item.provider_id);
                  const status = connectionStatus(item);
                  const failure = connectionFailure(item);
                  return (
                    <tr key={item.connection_id}>
                      <td>
                        <div className="integrations-name">
                          <strong>{item.display_name}</strong>
                          <span>{item.connection_id}</span>
                        </div>
                      </td>
                      <td>
                        <div className="integrations-name">
                          <strong>{provider?.display_name ?? item.provider_id}</strong>
                          <span>{item.provider_id}</span>
                        </div>
                      </td>
                      <td>
                        <StatusBadge tone={status.tone}>{status.label}</StatusBadge>
                      </td>
                      <td className="integrations-meta">{formatTimestamp(item.last_tested_at)}</td>
                      <td className="integrations-reason">{failure ? failureCopy(failure) : '—'}</td>
                      <td>
                        <div className="integrations-row-actions">
                          <button
                            type="button"
                            className="button button-ghost"
                            aria-label={`Kiểm tra ${item.display_name}`}
                            onClick={() => testMutation.mutate(item)}
                            disabled={testMutation.isPending}
                          >
                            Kiểm tra
                          </button>
                          <button
                            type="button"
                            className="button button-ghost"
                            aria-label={`Cấu hình ${item.display_name}`}
                            onClick={() => configureConnection(item)}
                          >
                            Cấu hình
                          </button>
                        </div>
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>
      </section>

      <div className="integrations-layout">
        <section className="integrations-panel" aria-labelledby="catalog-title">
          <Toolbar>
            <div className="integrations-panel-copy">
              <p className="integrations-kicker">Nguồn thêm connection</p>
              <h2 id="catalog-title">Catalogue provider</h2>
            </div>
            <span className="subtle">{catalogQuery.data?.total ?? 0} mục</span>
          </Toolbar>
          {catalog.length === 0 ? (
            <StatePanel
              state="empty"
              title="Catalogue trống"
              description="Chưa có provider nào được allow-list trong workspace này."
            />
          ) : (
            <div className="integrations-catalog">
              {catalog.map((entry) => (
                <article className="integrations-catalog-row" key={`${entry.provider_id}-${entry.version}`}>
                  <div>
                    <strong>{entry.display_name}</strong>
                    <p>
                      <span className="mono">{entry.provider_id}</span> · v{entry.version} · protocol {entry.protocol_version}
                    </p>
                  </div>
                  <button
                    className="button button-primary"
                    type="button"
                    aria-label={`Install ${entry.display_name}`}
                    onClick={() => installMutation.mutate(entry)}
                    disabled={installMutation.isPending}
                  >
                    {installMutation.isPending && installMutation.variables?.provider_id === entry.provider_id ? (
                      <RotateCw size={14} className="is-spinning" />
                    ) : (
                      <PlugZap size={14} />
                    )}
                    Cài đặt
                  </button>
                </article>
              ))}
            </div>
          )}
        </section>

        <section className="integrations-panel" aria-labelledby="connection-form-title">
          <Toolbar>
            <div className="integrations-panel-copy">
              <p className="integrations-kicker">Cấu hình</p>
              <h2 id="connection-form-title">{selectedConnection ? 'Chi tiết connection' : 'Thêm connection'}</h2>
            </div>
          </Toolbar>
          {selectedConnection ? (
            <div className="integrations-detail">
              <dl className="integrations-facts">
                <div>
                  <dt>Tên</dt>
                  <dd>{selectedConnection.display_name}</dd>
                </div>
                <div>
                  <dt>Mã connection</dt>
                  <dd className="mono">{selectedConnection.connection_id}</dd>
                </div>
                {Object.entries(selectedConnection.parameters)
                  .filter(([key]) => !isSecretField(selectedProvider, key))
                  .map(([key, value]) => (
                    <div key={key}>
                      <dt>{properties[key]?.title ?? key}</dt>
                      <dd>{typeof value === 'string' ? value : JSON.stringify(value)}</dd>
                    </div>
                  ))}
                {(selectedProvider?.secret_fields ?? Object.keys(selectedConnection.secrets)).map((key) =>
                  selectedConnection.secrets[key] ? (
                    <div key={key}>
                      <dt>{properties[key]?.title ?? key}</dt>
                      <dd>Đã cấu hình</dd>
                    </div>
                  ) : null,
                )}
              </dl>
            </div>
          ) : null}
          <form
            className="integrations-form"
            onSubmit={(event) => {
              event.preventDefault();
              connectionMutation.mutate();
            }}
          >
            <div className="integrations-field">
              <label htmlFor="integration-provider">Provider</label>
              <select
                id="integration-provider"
                className="select"
                value={selectedProvider?.provider_id ?? ''}
                onChange={(event) => {
                  setSelectedProviderId(event.target.value);
                  setSelectedConnectionId('');
                }}
              >
                {catalog.map((entry) => (
                  <option value={entry.provider_id} key={entry.provider_id}>
                    {entry.display_name}
                  </option>
                ))}
              </select>
            </div>
            <div className="integrations-field">
              <label htmlFor="integration-connection-id">Mã connection</label>
              <input
                id="integration-connection-id"
                className="select"
                required
                value={connectionId}
                onChange={(event) => setConnectionId(event.target.value)}
                placeholder="prometheus-prod"
                autoComplete="off"
              />
            </div>
            <div className="integrations-field">
              <label htmlFor="integration-display-name">Tên hiển thị</label>
              <input
                id="integration-display-name"
                className="select"
                required
                value={displayName}
                onChange={(event) => setDisplayName(event.target.value)}
                placeholder="Prometheus production"
              />
            </div>
            {Object.entries(properties).map(([key, schema]) => {
              const secret = isSecretField(selectedProvider, key);
              return (
                <div className="integrations-field" key={key}>
                  <label htmlFor={`integration-field-${key}`}>{schema.title ?? key}</label>
                  <input
                    id={`integration-field-${key}`}
                    className="select"
                    type={secret ? 'password' : 'text'}
                    value={parameters[key] ?? ''}
                    onChange={(event) => setParameters((current) => ({ ...current, [key]: event.target.value }))}
                    placeholder={schema.description ?? key}
                    autoComplete="off"
                  />
                  {secret ? (
                    <small>Secret không được gửi dưới dạng plaintext hay hiển thị lại từ server.</small>
                  ) : null}
                </div>
              );
            })}
            <button className="button button-primary" type="submit" disabled={connectionMutation.isPending || !selectedProvider}>
              {connectionMutation.isPending ? 'Đang lưu…' : 'Tạo connection'}
            </button>
          </form>
        </section>
      </div>

      <section className="integrations-panel" aria-labelledby="bindings-title">
        <Toolbar>
          <div className="integrations-panel-copy">
            <p className="integrations-kicker">Định tuyến</p>
            <h2 id="bindings-title">Binding mặc định</h2>
          </div>
        </Toolbar>
        <div className="integrations-bindings">
          {BINDABLE_CAPABILITIES.map((capability) => {
            const binding = bindingsQuery.data?.items.find((item) => item.capability === capability);
            return (
              <div className="integrations-binding-row" key={capability}>
                <span className="mono">{capability}</span>
                <span>{binding?.connection_id ?? 'Chưa gán'}</span>
                <select
                  className="select"
                  aria-label={`Gán ${capability}`}
                  value={binding?.connection_id ?? ''}
                  onChange={(event) => event.target.value && bindingMutation.mutate({ capability, id: event.target.value })}
                >
                  <option value="">Chọn connection</option>
                  {connections
                    .filter((item) => item.enabled)
                    .map((item) => (
                      <option value={item.connection_id} key={item.connection_id}>
                        {item.display_name}
                      </option>
                    ))}
                </select>
              </div>
            );
          })}
        </div>
      </section>

      <section className="integrations-panel" aria-labelledby="audit-title">
        <Toolbar>
          <div className="integrations-panel-copy">
            <p className="integrations-kicker">Truy vết</p>
            <h2 id="audit-title">Audit gần đây</h2>
          </div>
          <span className="subtle">{auditQuery.data?.total ?? 0} sự kiện</span>
        </Toolbar>
        {auditQuery.data?.items.length ? (
          <div className="integrations-table-scroll">
            <table className="integrations-table">
              <thead>
                <tr>
                  <th>Hành động</th>
                  <th>Tài nguyên</th>
                  <th>Kết quả</th>
                  <th>Tác nhân</th>
                  <th>Thời điểm</th>
                </tr>
              </thead>
              <tbody>
                {auditQuery.data.items.map((event) => (
                  <tr key={event.event_id}>
                    <td className="mono">{event.action}</td>
                    <td>
                      {event.resource_type} · <span className="mono">{event.resource_id}</span>
                    </td>
                    <td>
                      <StatusBadge
                        tone={event.outcome === 'SUCCEEDED' ? 'success' : event.outcome === 'FAILED' ? 'danger' : 'info'}
                      >
                        {event.outcome}
                      </StatusBadge>
                    </td>
                    <td>{event.actor}</td>
                    <td>{formatTimestamp(event.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <StatePanel state="empty" title="Chưa có audit event." description="Các thay đổi cấu hình và thao tác sẽ xuất hiện tại đây." />
        )}
      </section>
    </div>
  );
};

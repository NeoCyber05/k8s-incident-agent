import React, { useEffect, useMemo, useRef, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Link, useSearchParams } from 'react-router-dom';
import { ArrowUpRight, Cable, Crosshair, Flame, RefreshCw, TrendingUp, TriangleAlert } from 'lucide-react';
import { PageHeader } from '../../components/PageHeader';
import { StatePanel } from '../../components/StatePanel';
import { StatusBadge } from '../../components/StatusBadge';
import { StatusSummary } from '../../components/StatusSummary';
import {
  ItsModuleDisabledError,
  fetchItsActiveIncidents,
  fetchItsCorridors,
  fetchItsFieldState,
  fetchItsHeatmap,
  fetchItsTopology,
  itsQueryKeys,
} from './api';
import { FieldMap, type MapFocus } from './FieldMap';
import {
  buildCorridorLines,
  buildMapModel,
  FORECAST_LABEL,
  formatEta,
  HEALTH_LABEL,
  isImpacting,
  mapLayers,
  type MapNodeKind,
} from './model';
import { AiSummary, analysisFor, healthTone } from './NodePopup';
import { iconForKind } from './catalog';
import type { ItsIncident } from './types';
import './livemap.css';

const INCIDENT_STATUS_LABEL: Record<ItsIncident['status'], string> = {
  OPEN: 'Đang mở',
  RECOVERY_PENDING: 'Đã phục hồi',
  CLOSED: 'Đã đóng',
};

const NO_INCIDENTS: ItsIncident[] = [];

function formatClock(iso: string | undefined): string {
  if (!iso) return '—';
  return new Date(iso).toLocaleTimeString('vi-VN', { hour: '2-digit', minute: '2-digit', second: '2-digit' });
}

function rootLabel(incident: ItsIncident): string {
  const root = incident.root_alerts[0];
  if (!root) return incident.root_nodes.join(', ') || '—';
  return `${root.alert_name ?? 'Alert'} · ${root.node_id ?? '—'}`;
}

export const LiveMapPage: React.FC = () => {
  const [hiddenKinds, setHiddenKinds] = useState<Set<MapNodeKind>>(() => new Set());
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);
  const [focus, setFocus] = useState<MapFocus>(null);
  const [showHeat, setShowHeat] = useState(false);

  // Topology is editable via inventory; poll for changes.
  const topologyQuery = useQuery({
    queryKey: itsQueryKeys.topology,
    queryFn: fetchItsTopology,
    staleTime: 10_000,
    refetchInterval: 15_000,
    retry: false,
  });
  const enabled = topologyQuery.isSuccess;
  const stateQuery = useQuery({ queryKey: itsQueryKeys.state, queryFn: fetchItsFieldState, refetchInterval: 5000, enabled });
  const incidentsQuery = useQuery({
    queryKey: itsQueryKeys.incidents,
    queryFn: fetchItsActiveIncidents,
    refetchInterval: 10000,
    enabled,
  });
  const corridorsQuery = useQuery({
    queryKey: itsQueryKeys.corridors,
    queryFn: fetchItsCorridors,
    staleTime: 60_000,
    enabled,
  });
  const heatQuery = useQuery({
    queryKey: itsQueryKeys.heatmap(168),
    queryFn: () => fetchItsHeatmap(168),
    refetchInterval: 60_000,
    enabled: enabled && showHeat,
  });

  const [searchParams] = useSearchParams();
  const deepLinkApplied = useRef(false);

  const incidents = incidentsQuery.data?.incidents ?? NO_INCIDENTS;
  const model = useMemo(
    () => buildMapModel(topologyQuery.data?.nodes ?? [], stateQuery.data, incidents),
    [topologyQuery.data, stateQuery.data, incidents],
  );
  const layers = useMemo(() => mapLayers(model), [model]);
  const corridorLines = useMemo(
    () => buildCorridorLines(corridorsQuery.data?.corridors ?? [], model.sites),
    [corridorsQuery.data, model.sites],
  );
  const visibleKinds = useMemo(
    () => new Set(layers.map((layer) => layer.kind).filter((kind) => !hiddenKinds.has(kind))),
    [layers, hiddenKinds],
  );

  const refresh = () => {
    void stateQuery.refetch();
    void incidentsQuery.refetch();
  };
  const toggleKind = (kind: MapNodeKind) =>
    setHiddenKinds((current) => {
      const next = new Set(current);
      if (next.has(kind)) next.delete(kind);
      else next.add(kind);
      return next;
    });
  const focusIncident = (incidentId: string, instant = false) =>
    setFocus({ type: 'zone', incidentId, nonce: Date.now(), instant });
  const focusSite = (id: string, instant = false) => setFocus({ type: 'site', id, nonce: Date.now(), instant });
  const selectNode = (id: string, instant = false) => {
    setSelectedNodeId(id);
    setFocus({ type: 'node', id, nonce: Date.now(), instant });
  };

  // Deep links (?node=CB-01, ?site=nga-tu-so, ?incident=<id>) let Telegram cards
  // and runbooks open the map already focused on the relevant equipment.
  useEffect(() => {
    if (deepLinkApplied.current || model.nodes.length === 0) return;
    const node = searchParams.get('node');
    const site = searchParams.get('site');
    const incident = searchParams.get('incident');
    if (node && model.nodes.some((item) => item.id === node)) {
      selectNode(node, true);
    } else if (site && model.sites.some((item) => item.id === site)) {
      focusSite(site, true);
    } else if (incident && model.zones.some((zone) => zone.incidentId === incident)) {
      focusIncident(incident, true);
    } else if (incident && !incidentsQuery.isFetched) {
      return; // wait for incidents before giving up on the incident link
    }
    deepLinkApplied.current = true;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [model, incidentsQuery.isFetched]);

  const header = (
    <PageHeader
      className="livemap-header"
      eyebrow="AIOps-ITS · Field Operations"
      title="Bản đồ hạ tầng giao thông"
      description="Trạng thái trực tiếp của tủ kỹ thuật, thiết bị tại các nút giao; vùng ảnh hưởng được tính từ topology phụ thuộc, không suy đoán."
      actions={
        enabled ? (
          <>
            <span className="livemap-clock mono" aria-live="polite">
              Cập nhật {formatClock(stateQuery.data?.observed_at)}
            </span>
            <button
              type="button"
              className="livemap-button"
              onClick={refresh}
              disabled={stateQuery.isFetching || incidentsQuery.isFetching}
            >
              <RefreshCw size={14} className={stateQuery.isFetching ? 'is-spinning' : ''} aria-hidden="true" />
              Làm mới
            </button>
          </>
        ) : null
      }
    />
  );

  if (topologyQuery.isLoading) {
    return (
      <div className="livemap-page">
        {header}
        <StatePanel state="loading" title="Đang tải topology hạ tầng ITS…" />
      </div>
    );
  }
  if (topologyQuery.isError) {
    const disabled = topologyQuery.error instanceof ItsModuleDisabledError;
    return (
      <div className="livemap-page">
        {header}
        <StatePanel
          state={disabled ? 'unavailable' : 'error'}
          title={disabled ? 'Module ITS chưa được bật' : 'Không thể tải topology ITS'}
          description={
            disabled
              ? 'Bật ITS_MODULE_ENABLED=true cho backend và khởi động profile "its" (its-simulator) để xem bản đồ.'
              : topologyQuery.error.message
          }
        />
      </div>
    );
  }

  const openIncidents = incidents.filter(isImpacting).length;
  // Impacting incidents first, then those waiting to auto-close.
  const listedIncidents = [...incidents].sort((a, b) => Number(isImpacting(b)) - Number(isImpacting(a)));

  return (
    <div className="livemap-page">
      {header}

      <StatusSummary
        className="livemap-summary"
        items={[
          { label: 'Thiết bị hoạt động', value: `${model.devices.online}/${model.devices.total}` },
          { label: 'Suy giảm', value: model.devices.degraded, className: model.devices.degraded ? 'livemap-count-warning' : undefined },
          { label: 'Mất kết nối', value: model.devices.offline, className: model.devices.offline ? 'livemap-count-danger' : undefined },
          { label: 'Tủ cảnh báo', value: model.alertingCabinets, className: model.alertingCabinets ? 'livemap-count-danger' : undefined },
          { label: 'Sự cố đang mở', value: openIncidents, className: openIncidents ? 'livemap-count-danger' : undefined },
        ]}
      />

      {stateQuery.data && !stateQuery.data.available ? (
        <div className="livemap-banner" role="status">
          <TriangleAlert size={14} aria-hidden="true" />
          Không truy vấn được telemetry trực tiếp từ Prometheus — trạng thái thiết bị đang hiển thị là “Chưa rõ”.
        </div>
      ) : null}

      <div className="livemap-layout">
        <section className="livemap-map-frame" aria-label="Bản đồ thiết bị ITS">
          <FieldMap
            model={model}
            incidents={incidents}
            visibleKinds={visibleKinds}
            selectedNodeId={selectedNodeId}
            focus={focus}
            onSelectNode={(id) => selectNode(id)}
            onSelectSite={(id) => focusSite(id)}
            corridors={corridorLines}
            heatPoints={heatQuery.data?.points ?? []}
            showHeat={showHeat}
          />
          <div className="livemap-legend" aria-label="Chú giải">
            {(['online', 'degraded', 'offline', 'unknown'] as const).map((health) => (
              <span key={health} className="livemap-legend-item" data-health={health}>
                <i aria-hidden="true" />
                {HEALTH_LABEL[health]}
              </span>
            ))}
            <span className="livemap-legend-item livemap-legend-zone">
              <i aria-hidden="true" />
              Vùng ảnh hưởng
            </span>
            <span className="livemap-legend-item livemap-legend-forecast">
              <i aria-hidden="true" />
              Có dự báo sự cố
            </span>
            <span className="livemap-legend-item livemap-legend-corridor">
              <i aria-hidden="true" />
              Tuyến giao thông
            </span>
          </div>
        </section>

        <aside className="livemap-side">
          <section className="livemap-panel">
            <h2 className="livemap-panel-title">Lớp hiển thị</h2>
            <div className="livemap-layer-toggles" role="group" aria-label="Lớp hiển thị">
              {layers.map(({ kind, label, icon }) => {
                const Icon = iconForKind(kind, icon);
                return (
                  <button
                    key={kind}
                    type="button"
                    className="livemap-toggle"
                    aria-pressed={visibleKinds.has(kind)}
                    onClick={() => toggleKind(kind)}
                  >
                    <Icon size={14} />
                    {label}
                  </button>
                );
              })}
              <button
                type="button"
                className="livemap-toggle"
                aria-pressed={showHeat}
                onClick={() => setShowHeat((v) => !v)}
              >
                <Flame size={14} />
                Tần suất sự cố (7 ngày)
              </button>
            </div>
          </section>

          <section className="livemap-panel">
            <h2 className="livemap-panel-title">Nút giao</h2>
            <ul className="livemap-sites">
              {model.sites.map((site) => (
                <li key={site.id}>
                  <button
                    type="button"
                    className="livemap-site-row"
                    onClick={() => focusSite(site.id)}
                    data-health={site.health}
                  >
                    <i aria-hidden="true" />
                    <span className="livemap-site-row-name">{site.name}</span>
                    <span className="livemap-site-row-count mono">
                      {site.devicesOnline}/{site.devicesTotal} thiết bị hoạt động
                    </span>
                    <StatusBadge tone={healthTone(site.health)}>{HEALTH_LABEL[site.health]}</StatusBadge>
                  </button>
                </li>
              ))}
            </ul>
          </section>

          <section className="livemap-panel" aria-label="Dự báo sự cố">
            <h2 className="livemap-panel-title">
              <TrendingUp size={14} aria-hidden="true" />
              Dự báo sự cố
              <span className="livemap-panel-count mono">{model.forecasts.length}</span>
            </h2>
            {model.forecasts.length === 0 ? (
              <p className="livemap-empty">Không thiết bị nào có xu hướng tiến tới ngưỡng lỗi trong 1 giờ tới.</p>
            ) : (
              <ul className="livemap-forecasts">
                {model.forecasts.map(({ nodeId, siteName, forecast }) => (
                  <li key={`${nodeId}-${forecast.kind}`}>
                    <button
                      type="button"
                      className="livemap-forecast-row"
                      onClick={() => selectNode(nodeId)}
                      data-testid={`forecast-row-${nodeId}-${forecast.kind}`}
                    >
                      <span className="livemap-forecast-eta mono">~{formatEta(forecast.eta_seconds)}</span>
                      <span className="livemap-forecast-name">
                        <span className="mono">{nodeId}</span> · {FORECAST_LABEL[forecast.kind]}
                      </span>
                      <span className="livemap-forecast-site">{siteName}</span>
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </section>

          <section className="livemap-panel">
            <h2 className="livemap-panel-title">
              Sự cố hạ tầng
              <span className="livemap-panel-count mono">{openIncidents}</span>
            </h2>
            {incidentsQuery.isError ? (
              <p className="livemap-empty">Không tải được danh sách sự cố.</p>
            ) : listedIncidents.length === 0 ? (
              <p className="livemap-empty">Không có sự cố ITS đang mở. Toàn bộ nút giao hoạt động bình thường.</p>
            ) : (
              <ul className="livemap-incidents">
                {listedIncidents.map((incident) => (
                  <li
                    key={incident.incident_id}
                    className="livemap-incident"
                    data-status={incident.status}
                    data-testid={`its-incident-${incident.incident_id}`}
                  >
                    <div className="livemap-incident-head">
                      <StatusBadge tone={isImpacting(incident) ? 'danger' : 'success'}>
                        {INCIDENT_STATUS_LABEL[incident.status]}
                      </StatusBadge>
                      <span className="livemap-incident-time mono">{formatClock(incident.opened_at ?? undefined)}</span>
                    </div>
                    <p className="livemap-incident-title">
                      {incident.predictive ? <span className="livemap-badge-predictive">Cảnh báo sớm</span> : null}
                      {incident.title}
                    </p>
                    {!isImpacting(incident) ? (
                      <p className="livemap-incident-recovered">
                        Mọi cảnh báo đã hết, thiết bị hoạt động trở lại. Sự cố tự đóng lúc{' '}
                        <span className="mono">{formatClock(incident.close_after ?? undefined)}</span> nếu không tái phát.
                      </p>
                    ) : null}
                    <dl className="livemap-incident-facts">
                      <div>
                        <dt>Nguyên nhân gốc</dt>
                        <dd className="mono">{rootLabel(incident)}</dd>
                      </div>
                      <div>
                        <dt>Ảnh hưởng</dt>
                        <dd className="mono">
                          {incident.blast_radius?.devices.length ?? 0} thiết bị · {incident.symptom_count} cảnh báo gộp
                        </dd>
                      </div>
                    </dl>
                    <div className="livemap-ai livemap-ai-compact">
                      <AiSummary analysis={analysisFor(incident)} />
                    </div>
                    <div className="livemap-incident-actions">
                      {isImpacting(incident) ? (
                        <button type="button" className="livemap-button" onClick={() => focusIncident(incident.incident_id)}>
                          <Crosshair size={13} aria-hidden="true" />
                          Định vị
                        </button>
                      ) : incident.sites[0] ? (
                        <button type="button" className="livemap-button" onClick={() => focusSite(incident.sites[0])}>
                          <Crosshair size={13} aria-hidden="true" />
                          Xem nút giao
                        </button>
                      ) : (
                        <span />
                      )}
                      <Link className="livemap-link" to={`/incidents/${incident.incident_id}`}>
                        Chi tiết <ArrowUpRight size={13} aria-hidden="true" />
                      </Link>
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </section>

          <section className="livemap-panel">
            <h2 className="livemap-panel-title">
              <Cable size={14} aria-hidden="true" />
              Mạng truyền dẫn
            </h2>
            <ul className="livemap-links">
              {model.links.map((link) => (
                <li key={link.id}>
                  <span className="mono">{link.id}</span>
                  <span className="livemap-links-kind">{link.kind === 'uplink' ? 'Uplink' : 'Switch PoE'}</span>
                  <StatusBadge tone={healthTone(link.health)}>{HEALTH_LABEL[link.health]}</StatusBadge>
                </li>
              ))}
            </ul>
          </section>
        </aside>
      </div>
    </div>
  );
};

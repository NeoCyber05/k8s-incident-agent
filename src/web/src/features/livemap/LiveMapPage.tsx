import React, { useEffect, useMemo, useRef, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Link, useSearchParams } from 'react-router-dom';
import { ArrowUpRight, Cable, ChevronLeft, ChevronUp, Crosshair, Flame, Layers, MapPin, PanelLeftOpen, RefreshCw, Search, TrendingUp, TriangleAlert, X } from 'lucide-react';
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
import { filteredSites } from './clustering';
import type { ItsHealth, ItsIncident } from './types';
import './livemap.css';

const INCIDENT_STATUS_LABEL: Record<ItsIncident['status'], string> = {
  OPEN: 'Đang mở',
  RECOVERY_PENDING: 'Đã phục hồi',
  CLOSED: 'Đã đóng',
};

const NO_INCIDENTS: ItsIncident[] = [];
const TELEMETRY_FRESH_MS = 30_000;
type MapTab = 'sites' | 'incidents' | 'forecasts';
type HealthFilter = 'all' | 'alerting' | ItsHealth;
const normalizeSearch = (value: string) => value.normalize('NFD').replace(/[\u0300-\u036f]/g, '').replace(/đ/g, 'd').replace(/Đ/g, 'D').toLowerCase();
const matchesHealth = (health: ItsHealth, filter: HealthFilter) =>
  filter === 'all' || (filter === 'alerting' ? ['degraded', 'critical', 'offline'].includes(health) : health === filter || (filter === 'offline' && health === 'critical'));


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
  const [panelOpen, setPanelOpen] = useState(true);
  const [layersOpen, setLayersOpen] = useState(false);
  const [tab, setTab] = useState<MapTab>('sites');
  const [search, setSearch] = useState('');
  const [resultLimit, setResultLimit] = useState(50);
  const [forecastLimit, setForecastLimit] = useState(50);
  const [networkLimit, setNetworkLimit] = useState(50);
  const [networkOpen, setNetworkOpen] = useState(false);
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, []);
  const [healthFilter, setHealthFilter] = useState<HealthFilter>('all');
  useEffect(() => setResultLimit(50), [search, healthFilter, hiddenKinds, tab]);
  const focusNonce = useRef(0);
  const panelTriggerRef = useRef<HTMLButtonElement>(null);
  const searchInputRef = useRef<HTMLInputElement>(null);
  const layersTriggerRef = useRef<HTMLButtonElement>(null);
  const pendingControlFocus = useRef<'panel' | 'search' | 'layers' | null>(null);

  useEffect(() => {
    const target = pendingControlFocus.current;
    if (target === 'panel') panelTriggerRef.current?.focus();
    if (target === 'search') searchInputRef.current?.focus();
    if (target === 'layers') layersTriggerRef.current?.focus();
    pendingControlFocus.current = null;
  }, [panelOpen, layersOpen]);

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
  const observedAt = Date.parse(stateQuery.data?.observed_at ?? '');
  const observationAge = now - observedAt;
  const queryAge = now - stateQuery.dataUpdatedAt;
  const telemetryFresh = Boolean(stateQuery.data?.available && Number.isFinite(observedAt)
    && observationAge >= -5000 && observationAge <= TELEMETRY_FRESH_MS
    && queryAge >= -5000 && queryAge <= TELEMETRY_FRESH_MS);
  const model = useMemo(
    () => buildMapModel(topologyQuery.data?.nodes ?? [], telemetryFresh ? stateQuery.data : undefined, incidents),
    [topologyQuery.data, stateQuery.data, telemetryFresh, incidents],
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

  const filteredNodeIds = useMemo(() => new Set(model.nodes.filter((node) => matchesHealth(node.health, healthFilter)).map((node) => node.id)), [model.nodes, healthFilter]);
  const searchTerm = normalizeSearch(search.trim());
  const filteredNodes = model.nodes.filter(node => visibleKinds.has(node.kind) && filteredNodeIds.has(node.id));
  const deviceNodes = model.nodes.filter(node => node.kind !== 'cabinet');
  const cameraCount = deviceNodes.filter(node => ['camera', 'traffic_camera', 'anpr_camera'].includes(node.kind)).length;
  const simulatedCount = topologyQuery.data?.nodes.filter(node => node.kind === 'site' && (node.attributes.telemetry_source ?? 'simulator') === 'simulator').length ?? 0;
  const searchNodes = filteredNodes.filter((node) => filteredNodeIds.has(node.id) && normalizeSearch(`${node.id} ${node.siteName} ${node.typeInfo?.label_vi ?? ''}`).includes(searchTerm));
  const searchSites = filteredSites(model.sites, filteredNodes).filter((site) => normalizeSearch(`${site.id} ${site.name}`).includes(searchTerm));

  const refresh = () => {
    void topologyQuery.refetch();
    void corridorsQuery.refetch();
    if (showHeat) void heatQuery.refetch();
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
  const closePhoneSheet = () => {
    if (window.matchMedia?.('(max-width: 760px)').matches) setPanelOpen(false);
  };
  const togglePanel = (open: boolean) => {
    pendingControlFocus.current = open ? 'search' : 'panel';
    setPanelOpen(open);
  };
  const closeLayers = () => {
    pendingControlFocus.current = 'layers';
    setNetworkOpen(false);
    setLayersOpen(false);
  };
  const revealNodes = (ids: string[]) => {
    setHealthFilter('all');
    const targetIds = new Set(ids);
    const kinds = model.nodes.filter((node) => targetIds.has(node.id)).map((node) => node.kind);
    setHiddenKinds((current) => {
      const next = new Set(current);
      for (const kind of kinds) next.delete(kind);
      return next;
    });
  };
  const focusIncident = (incidentId: string, instant = false) => {
    closePhoneSheet();
    const incident = incidents.find((item) => item.incident_id === incidentId);
    if (incident) revealNodes([...incident.root_nodes, ...(incident.blast_radius?.devices ?? []), ...(incident.blast_radius?.cabinets ?? [])]);
    setFocus({ type: 'zone', incidentId, nonce: ++focusNonce.current, instant });
  };
  const focusSite = (id: string, instant = false) => {
    closePhoneSheet();
    revealNodes(model.nodes.filter((node) => node.site === id).map((node) => node.id));
    setFocus({ type: 'site', id, nonce: ++focusNonce.current, instant });
  };
  const selectNode = (id: string, instant = false) => {
    closePhoneSheet();
    revealNodes([id]);
    setSelectedNodeId(id);
    setFocus({ type: 'node', id, nonce: ++focusNonce.current, instant });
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

  const pageTitle = <h1 className="livemap-sr-only">Bản đồ ITS</h1>;
  if (topologyQuery.isLoading) {
    return <div className="livemap-page">{pageTitle}<StatePanel state="loading" title="Đang tải bản đồ ITS…" /></div>;
  }
  if (topologyQuery.isError) {
    const disabled = topologyQuery.error instanceof ItsModuleDisabledError;
    return (
      <div className="livemap-page">
        {pageTitle}
        <StatePanel state={disabled ? 'unavailable' : 'error'}
          title={disabled ? 'Module ITS chưa được bật' : 'Không thể tải topology ITS'}
          description={disabled ? 'Bật ITS_MODULE_ENABLED=true cho backend và khởi động profile "its" (its-simulator) để xem bản đồ.' : topologyQuery.error.message} />
        <button className="livemap-button" onClick={() => void topologyQuery.refetch()}>Thử lại</button>
      </div>
    );
  }
  const openIncidents = incidents.filter(isImpacting).length;
  const listedIncidents = [...incidents].sort((a, b) => Number(isImpacting(b)) - Number(isImpacting(a)));
  const tabs: { id: MapTab; label: string; count: number | string }[] = [
    { id: 'sites', label: 'Nút giao', count: model.sites.length },
    { id: 'incidents', label: 'Sự cố', count: incidentsQuery.isError ? '—' : openIncidents },
    { id: 'forecasts', label: 'Dự báo', count: model.forecasts.length },
  ];

  return (
    <div className="livemap-page">
      {pageTitle}
      <div className="livemap-toolbar">
        <StatusSummary className="livemap-summary" items={[
          { label: 'Camera', value: cameraCount },
          { label: 'Thiết bị khác', value: deviceNodes.length - cameraCount },
          { label: 'Thiết bị hoạt động', value: `${model.devices.online}/${model.devices.total}` },
          { label: 'Suy giảm', value: model.devices.degraded, className: model.devices.degraded ? 'livemap-count-warning' : undefined },
          { label: 'Mất kết nối', value: model.devices.offline, className: model.devices.offline ? 'livemap-count-danger' : undefined },
          { label: 'Tủ cảnh báo', value: model.alertingCabinets, className: model.alertingCabinets ? 'livemap-count-danger' : undefined },
          { label: 'Sự cố đang mở', value: incidentsQuery.isError || incidentsQuery.isLoading ? '—' : openIncidents, className: openIncidents ? 'livemap-count-danger' : undefined },
          ...(model.devices.unknown ? [{ label: 'Chưa rõ', value: model.devices.unknown }] : []),
        ]} />
        <div className="livemap-toolbar-actions">
          <span className="livemap-clock mono">Cập nhật {formatClock(stateQuery.data?.observed_at)}</span>
          <button type="button" className="livemap-button" onClick={refresh} disabled={stateQuery.isFetching || incidentsQuery.isFetching} title="Làm mới dữ liệu">
            <RefreshCw size={14} className={stateQuery.isFetching ? 'is-spinning' : ''} aria-hidden="true" /><span>Làm mới</span>
          </button>
        </div>
      </div>
      {stateQuery.isError || (stateQuery.data && !telemetryFresh) ? (
        <div className="livemap-banner" role="status">
          <TriangleAlert size={14} aria-hidden="true" />
          {stateQuery.isError ? 'Không tải được telemetry — trạng thái cũ sẽ chuyển sang “Chưa rõ” sau 30 giây. Thử làm mới.' : 'Telemetry không còn mới hoặc không khả dụng — trạng thái thiết bị là “Chưa rõ”.'}
        </div>
      ) : null}
      {simulatedCount > 0 ? <div className="livemap-inventory-note">{simulatedCount} điểm mô phỏng · Vị trí tổng hợp, telemetry từ simulator</div> : null}
      <section className="livemap-map-frame" aria-label="Bản đồ thiết bị ITS" data-panel-open={panelOpen}>
        <FieldMap model={model} incidents={incidents} visibleKinds={visibleKinds} visibleNodeIds={filteredNodeIds}
          selectedNodeId={selectedNodeId} focus={focus} panelOpen={panelOpen}
          onSelectNode={(id) => selectNode(id)} onSelectSite={(id) => focusSite(id)}
          corridors={corridorLines} heatPoints={heatQuery.data?.points ?? []} showHeat={showHeat} />

        {!panelOpen ? (
          <button ref={panelTriggerRef} type="button" className="livemap-panel-open livemap-button" aria-label="Mở bảng bản đồ" aria-expanded="false" aria-controls="livemap-browser" onClick={() => togglePanel(true)}>
            <PanelLeftOpen size={16} aria-hidden="true" /> Nút giao & cảnh báo
          </button>
        ) : (
          <aside className="livemap-side" id="livemap-browser" aria-label="Bảng bản đồ">
            <div className="livemap-browser-head">
              <strong><MapPin size={15} aria-hidden="true" /> Hạ tầng ITS</strong>
              <button type="button" className="livemap-icon-button" aria-label="Thu gọn bảng bản đồ" aria-expanded="true" aria-controls="livemap-browser" onClick={() => togglePanel(false)}><ChevronLeft size={17} aria-hidden="true" /></button>
            </div>
            <div className="livemap-search">
              <Search size={16} aria-hidden="true" />
              <input ref={searchInputRef} type="search" aria-label="Tìm thiết bị hoặc nút giao" placeholder="Tìm thiết bị, nút giao…" value={search} onChange={(event) => setSearch(event.target.value)} />
              {search ? <button type="button" className="livemap-icon-button" aria-label="Xóa tìm kiếm" onClick={() => setSearch('')}><X size={14} aria-hidden="true" /></button> : null}
            </div>
            <select className="livemap-health-filter" aria-label="Lọc trạng thái" value={healthFilter} onChange={(event) => setHealthFilter(event.target.value as HealthFilter)}>
              <option value="all">Tất cả trạng thái</option><option value="alerting">Có cảnh báo</option>
              <option value="online">Hoạt động</option><option value="degraded">Suy giảm</option>
              <option value="offline">Mất kết nối / nghiêm trọng</option><option value="unknown">Chưa rõ</option>
            </select>
            {!searchTerm ? (
              <div className="livemap-tabs" role="tablist" aria-label="Thông tin bản đồ" onKeyDown={(event) => {
                const buttons = Array.from(event.currentTarget.querySelectorAll<HTMLButtonElement>('[role="tab"]'));
                const index = buttons.indexOf(document.activeElement as HTMLButtonElement);
                const next = event.key === 'ArrowRight' ? (index + 1) % buttons.length : event.key === 'ArrowLeft' ? (index + buttons.length - 1) % buttons.length : event.key === 'Home' ? 0 : event.key === 'End' ? buttons.length - 1 : -1;
                if (next >= 0) { event.preventDefault(); buttons[next].focus(); buttons[next].click(); }
              }}>
                {tabs.map((item) => <button type="button" key={item.id} role="tab" id={`livemap-tab-${item.id}`} aria-selected={tab === item.id} tabIndex={tab === item.id ? 0 : -1} aria-controls={`livemap-panel-${item.id}`} onClick={() => setTab(item.id)}>
                  {item.label}<span className="mono" data-alert={item.id === 'incidents' && openIncidents > 0}>{item.count}</span>
                </button>)}
              </div>
            ) : null}
            <div className="livemap-panel-content">
              {searchTerm ? (
                <section aria-label="Kết quả tìm kiếm">
                  <h2 className="livemap-panel-title">Kết quả tìm kiếm <span className="livemap-panel-count">{searchSites.length + searchNodes.length}</span></h2>
                  {!searchSites.length && !searchNodes.length ? <p className="livemap-empty">Không tìm thấy. Thử tên nút giao hoặc mã thiết bị khác.</p> : null}
                  <ul className="livemap-search-results">
                    {searchSites.slice(0, resultLimit).map((site) => <li key={site.id}><button className="livemap-result" onClick={() => focusSite(site.id)}><MapPin size={15} /><span><strong>{site.name}</strong><small>Nút giao · {site.devicesTotal} thiết bị</small></span><Crosshair size={13} /></button></li>)}
                    {searchNodes.slice(0, Math.max(0, resultLimit - searchSites.length)).map((node) => { const Icon = iconForKind(node.kind, node.typeInfo?.icon); return <li key={node.id}><button className="livemap-result" onClick={() => selectNode(node.id)}><Icon size={15} /><span><strong className="mono">{node.id}</strong><small>{node.siteName} · {HEALTH_LABEL[node.health]}</small></span><Crosshair size={13} /></button></li>; })}
                  </ul>
                  {searchSites.length + searchNodes.length > resultLimit ? <button type="button" className="livemap-button livemap-load-more" onClick={() => setResultLimit(value => value + 50)}>Xem thêm · {Math.min(resultLimit, searchSites.length + searchNodes.length)}/{searchSites.length + searchNodes.length}</button> : null}
                </section>
              ) : (
                <div role="tabpanel" id={`livemap-panel-${tab}`} aria-labelledby={`livemap-tab-${tab}`}>
                  {tab === 'sites' ? (
                    <section aria-label="Nút giao">
                      <p className="livemap-panel-hint">Chọn nút giao để xem thiết bị</p>
                      {!searchSites.length ? <p className="livemap-empty">Không có nút giao khớp bộ lọc.</p> : null}
                      <ul className="livemap-sites">
                        {searchSites.slice(0, resultLimit).map((site) => <li key={site.id}><button type="button" className="livemap-site-row" onClick={() => focusSite(site.id)} data-health={site.health}>
                          <i aria-hidden="true" /><span className="livemap-site-row-name">{site.name}</span>
                          <span className="livemap-site-row-count mono">{site.devicesOnline}/{site.devicesTotal} thiết bị hoạt động</span>
                          <StatusBadge tone={healthTone(site.health)}>{HEALTH_LABEL[site.health]}</StatusBadge>
                        </button></li>)}
                      </ul>
                      {searchSites.length > resultLimit ? <button type="button" className="livemap-button livemap-load-more" onClick={() => setResultLimit(value => value + 50)}>Xem thêm nút giao · {resultLimit}/{searchSites.length}</button> : null}
                    </section>
                  ) : tab === 'incidents' ? (
                    <section aria-label="Sự cố hạ tầng">
                                  {incidentsQuery.isLoading ? (
              <p className="livemap-empty">Đang tải sự cố…</p>
            ) : incidentsQuery.isError ? (
              <p className="livemap-empty">Không tải được danh sách sự cố.</p>
            ) : listedIncidents.length === 0 ? (
              <p className="livemap-empty">Không có sự cố ITS đang mở.</p>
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
                  ) : (
                    <section aria-label="Dự báo sự cố">
                      <p className="livemap-panel-hint"><TrendingUp size={13} /> Xu hướng tiến tới ngưỡng lỗi</p>
                                  {model.forecasts.length === 0 ? (
              <p className="livemap-empty">Không thiết bị nào có xu hướng tiến tới ngưỡng lỗi trong 1 giờ tới.</p>
            ) : (
              <ul className="livemap-forecasts">
                {model.forecasts.slice(0, forecastLimit).map(({ nodeId, siteName, forecast }) => (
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
            {model.forecasts.length > forecastLimit ? <button type="button" className="livemap-button livemap-load-more" onClick={() => setForecastLimit(value => value + 50)}>Xem thêm dự báo · {forecastLimit}/{model.forecasts.length}</button> : null}

                    </section>
                  )}
                </div>
              )}
            </div>
          </aside>
        )}

        <div className="livemap-tools" aria-label="Công cụ bản đồ">
          <button type="button" className="livemap-icon-button" aria-label="Xem toàn bộ hạ tầng" title="Xem toàn bộ hạ tầng" onClick={() => { setSelectedNodeId(null); setFocus({ type: 'all', nonce: ++focusNonce.current }); }}><Crosshair size={18} aria-hidden="true" /></button>
          <button ref={layersTriggerRef} type="button" className="livemap-icon-button" aria-label="Lớp hiển thị" title="Lớp hiển thị" aria-expanded={layersOpen} aria-controls="livemap-layers" onClick={() => layersOpen ? closeLayers() : setLayersOpen(true)}><Layers size={18} aria-hidden="true" /></button>
          <button type="button" className="livemap-icon-button" aria-label="Tần suất sự cố (7 ngày)" title="Tần suất sự cố (7 ngày)" aria-pressed={showHeat} onClick={() => setShowHeat(!showHeat)}><Flame size={18} aria-hidden="true" /></button>
        </div>
        {layersOpen ? <section className="livemap-layers-popover" id="livemap-layers" aria-label="Lớp hiển thị" onKeyDown={(event) => { if (event.key === 'Escape') closeLayers(); }}>
          <div className="livemap-browser-head"><h2 className="livemap-panel-title">Lớp hiển thị</h2><button type="button" className="livemap-icon-button" aria-label="Đóng lớp hiển thị" onClick={closeLayers}><X size={16} /></button></div>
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

          <details className="livemap-network"><summary onClick={() => setNetworkOpen(value => !value)}><Cable size={14} /> Mạng truyền dẫn ({model.links.length})</summary>{networkOpen ? <><ul className="livemap-links">
              {model.links.slice(0, networkLimit).map((link) => (
                <li key={link.id}>
                  <span className="mono">{link.id}</span>
                  <span className="livemap-links-kind">{link.kind === 'uplink' ? 'Uplink' : 'Switch PoE'}</span>
                  <StatusBadge tone={healthTone(link.health)}>{HEALTH_LABEL[link.health]}</StatusBadge>
                </li>
              ))}
            </ul>
            {model.links.length > networkLimit ? <button type="button" className="livemap-button livemap-load-more" onClick={() => setNetworkLimit(value => value + 50)}>Xem thêm mạng · {networkLimit}/{model.links.length}</button> : null}</> : null}
</details>
        </section> : null}
        {showHeat && (heatQuery.isLoading || heatQuery.isError) ? <div className="livemap-layer-status" role="status">{heatQuery.isError ? 'Không tải được tần suất sự cố. Thử làm mới.' : 'Đang tải tần suất sự cố…'}</div> : null}
        {corridorsQuery.isError ? <div className="livemap-corridor-status" role="status">Không tải được tuyến giao thông.</div> : null}
        <details className="livemap-legend" aria-label="Chú giải">
          <summary>Chú giải <ChevronUp size={12} aria-hidden="true" /></summary>
          <div className="livemap-legend-items">
            {(['online', 'degraded', 'offline', 'critical', 'unknown'] as const).map((health) => <span key={health} className="livemap-legend-item" data-health={health}><i aria-hidden="true" />{HEALTH_LABEL[health]}</span>)}
            <span className="livemap-legend-item livemap-legend-zone"><i aria-hidden="true" />Vùng ảnh hưởng</span>
            <span className="livemap-legend-item livemap-legend-forecast"><i aria-hidden="true" />Có dự báo sự cố</span>
            <span className="livemap-legend-item livemap-legend-corridor"><i aria-hidden="true" />Tuyến giao thông</span>
          </div>
        </details>
        {!model.nodes.length ? <div className="livemap-no-nodes" role="status">Chưa có thiết bị có tọa độ. <Link to="/inventory">Thêm vị trí thiết bị</Link></div> : null}
      </section>
    </div>
  );
};

import React, { useEffect, useState } from 'react';
import { useIsFetching, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { ArrowUpRight, RotateCw, SlidersHorizontal } from 'lucide-react';
import { PageHeader } from '../../components/PageHeader';
import { StatePanel } from '../../components/StatePanel';
import { fetchDashboardOverview } from './api';
import { fetchIncidentSummary, incidentKeys } from '../incidents/api';
import {
  ItsModuleDisabledError,
  fetchItsActiveIncidents,
  fetchItsFieldState,
  fetchItsTopology,
  itsQueryKeys,
} from '../livemap/api';
import { ItsFieldOverview } from './ItsFieldOverview';
import { MetricExplorerView } from './MetricExplorerView';
import { LokiLogExplorerView } from './LokiLogExplorerView';
import { DashboardSignals } from './DashboardSignals';
import './dashboard.css';

const PANELS = { signals: 'Chỉ số vận hành', sources: 'Luồng quan sát', incidents: 'Sự cố cần xử lý', alerts: 'Cảnh báo đang phát' };
const DEFAULT_PANELS = { signals: true, sources: true, incidents: true, alerts: true };

function readPanels(): typeof DEFAULT_PANELS {
  try {
    const saved = JSON.parse(localStorage.getItem('dashboard.panels.v1') ?? '{}');
    return Object.fromEntries(Object.entries(DEFAULT_PANELS).map(([key, value]) =>
      [key, typeof saved?.[key] === 'boolean' ? saved[key] : value])) as typeof DEFAULT_PANELS;
  } catch { return DEFAULT_PANELS; }
}

export const DashboardPage: React.FC = () => {
  const queryClient = useQueryClient();
  const [panels, setPanels] = useState(readPanels);
  const [customizing, setCustomizing] = useState(false);
  const [activeTab, setActiveTab] = useState<'its' | 'metrics' | 'logs'>('its');
  const [timeRangeMinutes, setTimeRangeMinutes] = useState<number>(15);
  const [refreshInterval, setRefreshInterval] = useState<number>(10000);
  const refetchInterval = refreshInterval || false;
  useEffect(() => {
    try { localStorage.setItem('dashboard.panels.v1', JSON.stringify(panels)); } catch { /* Preferences remain usable when storage is blocked. */ }
  }, [panels]);

  const { data: incidentSummary, isPending: incidentsPending, isError: incidentsError, refetch: refetchIncidents } = useQuery({
    queryKey: incidentKeys.summary(),
    queryFn: fetchIncidentSummary,
    refetchInterval,
  });

  const { data, isPending, isError, error, refetch } = useQuery({
    queryKey: ['dashboard', 'overview'],
    queryFn: () => fetchDashboardOverview(),
    refetchInterval,
  });

  const topologyQuery = useQuery({ queryKey: itsQueryKeys.topology, queryFn: fetchItsTopology });
  const stateQuery = useQuery({ queryKey: itsQueryKeys.state, queryFn: fetchItsFieldState, refetchInterval });
  const itsIncidentsQuery = useQuery({ queryKey: itsQueryKeys.incidents, queryFn: fetchItsActiveIncidents, refetchInterval });

  const itsQueries = [topologyQuery, stateQuery];
  const dashboardFetching = useIsFetching({ queryKey: ['dashboard'] });
  const refreshing = dashboardFetching > 0 || topologyQuery.isFetching || stateQuery.isFetching || itsIncidentsQuery.isFetching || incidentsPending;
  const itsDisabled = itsQueries.some((q) => q.error instanceof ItsModuleDisabledError);
  const itsError = itsQueries.find((q) => q.isError && !(q.error instanceof ItsModuleDisabledError));
  const predictiveIncidents = itsIncidentsQuery.data?.incidents.filter((incident) => incident.predictive).length;

  const alertsSummary = data?.alerts_summary;
  const loki = data?.loki;
  const firing = alertsSummary?.firing;
  const critical = alertsSummary?.critical;
  const warning = alertsSummary?.warning;
  const openIncidents = incidentSummary?.open_count;
  const criticalIncidents = incidentSummary?.critical_count;
  const recoveryPendingIncidents = incidentSummary?.recovery_pending_count;
  const lokiDown = Boolean(loki && !['UP', 'READY'].includes(loki.status.toUpperCase()));

  const observedAt = stateQuery.data?.observed_at ?? data?.timestamp;
  const updatedTimeStr = observedAt
    ? new Date(observedAt).toLocaleTimeString('vi-VN', { hour: '2-digit', minute: '2-digit', hour12: false })
    : null;

  const refreshAll = () => {
    refetch();
    refetchIncidents();
    stateQuery.refetch();
    itsIncidentsQuery.refetch();
    topologyQuery.refetch();
    queryClient.invalidateQueries({ queryKey: ['telemetry'] });
    queryClient.invalidateQueries({ queryKey: ['dashboard', 'signal'] });
  };

  return (
    <div className="dashboard-page">
      <PageHeader
        eyebrow="Không gian giám sát"
        title="Tổng quan vận hành"
        description="Theo dõi tín hiệu, mở biểu đồ và đi thẳng đến dữ liệu cần kiểm tra."
        actions={
          <div className="dashboard-header-actions">
            <button type="button" className="button" aria-expanded={customizing} aria-controls="dashboard-customize" onClick={() => setCustomizing(value => !value)}><SlidersHorizontal size={14} />Tùy biến</button>
            <select className="select dashboard-header-select" aria-label="Khoảng thời gian" value={timeRangeMinutes} onChange={event => setTimeRangeMinutes(Number(event.target.value))}>
              <option value={5}>5 phút gần nhất</option><option value={15}>15 phút gần nhất</option><option value={30}>30 phút gần nhất</option>
              <option value={60}>1 giờ gần nhất</option><option value={360}>6 giờ gần nhất</option><option value={1440}>24 giờ gần nhất</option>
            </select>
            <select
              id="refresh-select"
              className="select dashboard-header-select"
              aria-label="Tự làm mới"
              value={refreshInterval}
              onChange={(event) => setRefreshInterval(Number(event.target.value))}
            >
              <option value={0}>Không tự làm mới</option>
              <option value={5000}>Làm mới 5 giây</option>
              <option value={10000}>Làm mới 10 giây</option>
              <option value={30000}>Làm mới 30 giây</option>
            </select>
            <span className="dashboard-updated">{updatedTimeStr ? `Dữ liệu lúc ${updatedTimeStr}` : 'Chưa có thời điểm cập nhật'}</span>
            <button
              type="button"
              className="button button-icon"
              onClick={refreshAll}
              disabled={refreshing}
              aria-label="Làm mới tổng quan"
            >
              <RotateCw size={15} className={refreshing ? 'is-spinning' : ''} />
            </button>
          </div>
        }
      />

      {customizing && <section id="dashboard-customize" className="dashboard-customize" aria-label="Tùy biến dashboard">
        <div><strong>Panel hiển thị</strong><span>Lưu trên trình duyệt này</span></div>
        {Object.entries(PANELS).map(([key, label]) => <label key={key}><input type="checkbox" checked={panels[key as keyof typeof panels]}
          onChange={event => setPanels(current => ({ ...current, [key]: event.target.checked }))} />{label}</label>)}
        <button type="button" className="dashboard-inline-action" onClick={() => setPanels(DEFAULT_PANELS)}>Khôi phục mặc định</button>
      </section>}

      <DashboardSignals data={data} pending={isPending} failed={isError} timeRangeMinutes={timeRangeMinutes} refreshInterval={refreshInterval}
        showSignals={panels.signals} showSources={panels.sources} onLogs={() => { setActiveTab('logs'); document.getElementById('dashboard-explorers')?.scrollIntoView({ block: 'start' }); }} onRetry={() => refetch()} />

      {(panels.incidents || panels.alerts) && <div className="dashboard-operational-grid" data-single={!panels.incidents || !panels.alerts || undefined}>
        {panels.incidents && <section className="dash-panel" aria-label="Áp lực sự cố">
          <header className="dash-panel-head">
            <h2>Sự cố cần xử lý</h2>
            {incidentSummary && !incidentsError && (
              <span className="dash-status" data-tone={openIncidents ? 'warning' : 'ok'}>
                {openIncidents ? 'Cần ưu tiên xử lý' : 'Chưa có sự cố đang mở'}
              </span>
            )}
            <Link className="dash-panel-link" to="/">Hàng đợi <ArrowUpRight size={14} /></Link>
          </header>
          {incidentsPending ? <p className="dashboard-availability" role="status">Đang tải tình trạng sự cố…</p> :
            incidentsError || !incidentSummary ? <div className="dashboard-availability" role="alert">Chưa lấy được tình trạng sự cố. <button type="button" className="dashboard-inline-action" onClick={() => refetchIncidents()}>Thử lại</button></div> : (
              <div className="dash-stats">
                <Link className="dash-stat is-primary" to="/?status=OPEN" aria-label={`${openIncidents} sự cố đang mở`} data-active={openIncidents ? 'warning' : undefined}>
                  <span>Đang mở</span><strong>{openIncidents}</strong>
                </Link>
                <Link className="dash-stat" to="/?severity=critical" aria-label={`${criticalIncidents} sự cố mức nghiêm trọng`} data-active={criticalIncidents ? 'danger' : undefined}>
                  <span>Nghiêm trọng</span><strong>{criticalIncidents}</strong>
                </Link>
                <Link className="dash-stat" to="/?status=RECOVERY_PENDING" aria-label={`${recoveryPendingIncidents} sự cố chờ khôi phục`} data-active={recoveryPendingIncidents ? 'info' : undefined}>
                  <span>Chờ khôi phục</span><strong>{recoveryPendingIncidents}</strong>
                </Link>
                {predictiveIncidents != null && (
                  <Link className="dash-stat" to="/map" aria-label={`${predictiveIncidents} sự cố dự báo`} data-active={predictiveIncidents ? 'info' : undefined}>
                    <span>Dự báo</span><strong>{predictiveIncidents}</strong>
                  </Link>
                )}
              </div>
            )}
        </section>}

        {panels.alerts && <section className="dash-panel" aria-label="Cảnh báo kỹ thuật">
          <header className="dash-panel-head">
            <h2>Cảnh báo đang phát</h2>
            <Link className="dash-panel-link" to="/alerts?status=FIRING">Xem cảnh báo <ArrowUpRight size={14} /></Link>
          </header>
          {isPending ? <p className="dashboard-availability" role="status">Đang tải cảnh báo…</p> : isError ? <div className="dashboard-availability" role="alert">Không tải được cảnh báo. {(error as Error).message} <button type="button" className="dashboard-inline-action" onClick={() => refetch()}>Thử lại</button></div> : (
            <div className="dash-stats">
              <div className="dash-stat is-primary" data-active={firing ? 'warning' : undefined}>
                <span>Đang phát</span><strong className={firing == null ? 'is-unavailable' : undefined}>{firing ?? 'Chưa có dữ liệu'}</strong>
              </div>
              <div className="dash-stat" data-active={critical ? 'danger' : undefined}>
                <span>Nghiêm trọng</span><strong className={critical == null ? 'is-unavailable' : undefined}>{critical ?? 'Chưa có dữ liệu'}</strong>
              </div>
              <div className="dash-stat" data-active={warning ? 'warning' : undefined}>
                <span>Mức cảnh báo</span><strong className={warning == null ? 'is-unavailable' : undefined}>{warning ?? 'Chưa có dữ liệu'}</strong>
              </div>
            </div>
          )}
        </section>}
      </div>}

      <section id="dashboard-explorers" className="dash-panel dashboard-telemetry" aria-label="Hạ tầng giao thông">
        <header className="dash-panel-head dash-telemetry-head">
          <h2>Hạ tầng giao thông</h2>
          <div className="dashboard-nav-tabs" aria-label="Khám phá telemetry">
            <button
              type="button"
              className={`dashboard-nav-btn ${activeTab === 'its' ? 'is-active' : ''}`}
              aria-pressed={activeTab === 'its'}
              onClick={() => setActiveTab('its')}
            >
              Tổng quan ITS
            </button>
            <button
              type="button"
              className={`dashboard-nav-btn ${activeTab === 'metrics' ? 'is-active' : ''}`}
              aria-pressed={activeTab === 'metrics'}
              onClick={() => setActiveTab('metrics')}
            >
              Chỉ số
            </button>
            <button
              type="button"
              className={`dashboard-nav-btn ${activeTab === 'logs' ? 'is-active' : ''}`}
              aria-pressed={activeTab === 'logs'}
              onClick={() => setActiveTab('logs')}
            >
              Nhật ký{loki?.stream_count != null ? ` (${loki.stream_count})` : ''}
            </button>
          </div>
        </header>

        {lokiDown && (
          <StatePanel
            state="unavailable"
            title="Mất kết nối nguồn nhật ký"
            description="Tạm thời không xem được nhật ký tập trung."
          />
        )}

        <div className="dashboard-tab-content">
          {activeTab === 'its' && (
            itsDisabled ? (
              <StatePanel state="unavailable" title="Module ITS chưa bật" description="Bật module ITS trong cấu hình để giám sát hạ tầng hiện trường." />
            ) : itsError ? (
              <div className="dashboard-availability" role="alert">
                Không tải được dữ liệu hạ tầng. {(itsError.error as Error).message}
                <button type="button" className="dashboard-inline-action" onClick={() => { topologyQuery.refetch(); stateQuery.refetch(); }}>Thử lại</button>
              </div>
            ) : topologyQuery.data && stateQuery.data ? (
              <ItsFieldOverview
                topology={topologyQuery.data.nodes}
                state={stateQuery.data}
              />
            ) : (
              <p className="dashboard-availability" role="status">Đang tải hạ tầng giao thông…</p>
            )
          )}

          {activeTab === 'metrics' && (
            <div className="overview-stack">
              <MetricExplorerView timeRangeMinutes={timeRangeMinutes} refreshInterval={refreshInterval} />
            </div>
          )}

          {activeTab === 'logs' && <LokiLogExplorerView activeServices={loki?.active_services || []} refreshInterval={refreshInterval} timeRangeMinutes={timeRangeMinutes} />}
        </div>
      </section>
    </div>
  );
};

import React, { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { ArrowUpRight, RotateCw } from 'lucide-react';
import { PageHeader } from '../../components/PageHeader';
import { StatePanel } from '../../components/StatePanel';
import { Toolbar } from '../../components/Toolbar';
import { fetchDashboardOverview } from './api';
import { fetchIncidentSummary, incidentKeys } from '../incidents/api';
import {
  ItsModuleDisabledError,
  fetchItsActiveIncidents,
  fetchItsCorridors,
  fetchItsFieldState,
  fetchItsTopology,
  itsQueryKeys,
} from '../livemap/api';
import { ItsFieldOverview } from './ItsFieldOverview';
import { MetricExplorerView } from './MetricExplorerView';
import { LokiLogExplorerView } from './LokiLogExplorerView';
import './dashboard.css';

export const DashboardPage: React.FC = () => {
  const [activeTab, setActiveTab] = useState<'its' | 'promql' | 'logs'>('its');
  const [timeRangeMinutes, setTimeRangeMinutes] = useState<number>(15);
  const [refreshInterval, setRefreshInterval] = useState<number>(10000);
  const [corridorId, setCorridorId] = useState<string>('');
  const refetchInterval = refreshInterval || false;

  const { data: incidentSummary, isPending: incidentsPending, isError: incidentsError, refetch: refetchIncidents } = useQuery({
    queryKey: incidentKeys.summary(),
    queryFn: fetchIncidentSummary,
    refetchInterval,
  });

  const { data, isPending, isFetching, isError, error, refetch } = useQuery({
    queryKey: ['dashboard', 'overview'],
    queryFn: () => fetchDashboardOverview(),
    refetchInterval,
  });

  const topologyQuery = useQuery({ queryKey: itsQueryKeys.topology, queryFn: fetchItsTopology });
  const stateQuery = useQuery({ queryKey: itsQueryKeys.state, queryFn: fetchItsFieldState, refetchInterval });
  const corridorsQuery = useQuery({ queryKey: itsQueryKeys.corridors, queryFn: fetchItsCorridors });
  const itsIncidentsQuery = useQuery({ queryKey: itsQueryKeys.incidents, queryFn: fetchItsActiveIncidents, refetchInterval });

  const corridors = corridorsQuery.data?.corridors ?? [];
  const itsQueries = [topologyQuery, stateQuery];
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
  const lokiDown = Boolean(loki && loki.status.toUpperCase() !== 'UP');

  const observedAt = stateQuery.data?.observed_at ?? data?.timestamp;
  const updatedTimeStr = observedAt
    ? new Date(observedAt).toLocaleTimeString('vi-VN', { hour: '2-digit', minute: '2-digit', hour12: false })
    : null;

  const refreshAll = () => {
    refetch();
    refetchIncidents();
    stateQuery.refetch();
    itsIncidentsQuery.refetch();
  };

  return (
    <div className="dashboard-page">
      <PageHeader
        eyebrow="Vận hành"
        title="Tổng quan vận hành"
        description="Sự cố, cảnh báo và sức khỏe hạ tầng giao thông trường."
        actions={
          <div className="dashboard-header-actions">
          <span className="dashboard-updated">{updatedTimeStr ? `Dữ liệu lúc ${updatedTimeStr}` : 'Chưa có thời điểm cập nhật'}</span>
          <button
            type="button"
            className="button button-icon"
            onClick={refreshAll}
            disabled={isFetching}
            aria-label="Làm mới tổng quan"
          >
            <RotateCw size={15} className={isFetching ? 'is-spinning' : ''} />
          </button>
          </div>
        }
      />

      <Toolbar>
        <div className="dashboard-toolbar-fields">
          <div className="dashboard-field">
            <label htmlFor="corridor-select">Tuyến</label>
            <select
              id="corridor-select"
              className="select"
              value={corridorId}
              onChange={(event) => setCorridorId(event.target.value)}
            >
              <option value="">Tất cả tuyến</option>
              {corridors.map((corridor) => (
                <option key={corridor.id} value={corridor.id}>{corridor.name}</option>
              ))}
            </select>
          </div>
          <div className="dashboard-field">
            <label htmlFor="refresh-select">Tự làm mới</label>
            <select
              id="refresh-select"
              className="select"
              value={refreshInterval}
              onChange={(event) => setRefreshInterval(Number(event.target.value))}
            >
              <option value={0}>Tắt</option>
              <option value={5000}>Mỗi 5 giây</option>
              <option value={10000}>Mỗi 10 giây</option>
              <option value={30000}>Mỗi 30 giây</option>
            </select>
          </div>
        </div>
      </Toolbar>

          <div className="dashboard-operational-grid">
            <section className="dashboard-pressure" aria-label="Áp lực sự cố">
              <div className="dashboard-surface-heading"><span className="dashboard-overline">Toàn hệ thống</span><h2>Sự cố cần xử lý</h2></div>
              {incidentsPending ? <p className="dashboard-availability" role="status">Đang tải tình trạng sự cố…</p> :
                incidentsError || !incidentSummary ? <div className="dashboard-availability" role="alert">Chưa lấy được tình trạng sự cố. <button type="button" className="dashboard-inline-action" onClick={() => refetchIncidents()}>Thử lại</button></div> : <>
                  <div className="dashboard-incident-primary"><Link to="/?status=OPEN" aria-label={`${openIncidents} sự cố đang mở`}>{openIncidents}</Link><span>đang mở</span></div>
                  <p className="dashboard-incident-context">{openIncidents === 0 ? 'Chưa có sự cố đang mở trong hàng đợi.' : 'Xem hàng đợi để xác định mức ưu tiên xử lý.'}</p>
                  <div className="dashboard-incident-breakdown">
                    <Link to="/?severity=critical" aria-label={`${criticalIncidents} sự cố mức nghiêm trọng`}><strong>{criticalIncidents}</strong><span>Nghiêm trọng</span></Link>
                    <Link to="/?status=RECOVERY_PENDING" aria-label={`${recoveryPendingIncidents} sự cố chờ khôi phục`}><strong>{recoveryPendingIncidents}</strong><span>Chờ khôi phục</span></Link>
                    {predictiveIncidents != null && (
                      <Link to="/map" aria-label={`${predictiveIncidents} sự cố dự báo`}><strong>{predictiveIncidents}</strong><span>Dự báo</span></Link>
                    )}
                  </div>
                </>}
              <Link className="dashboard-panel-action" to="/">Mở hàng đợi sự cố <ArrowUpRight size={16} /></Link>
            </section>

            <section className="dashboard-alerts" aria-label="Cảnh báo kỹ thuật">
              <div className="dashboard-surface-heading"><span className="dashboard-overline">Toàn hệ thống</span><h2>Cảnh báo đang phát</h2></div>
              {isPending ? <p className="dashboard-availability" role="status">Đang tải cảnh báo…</p> : isError ? <div className="dashboard-availability" role="alert">Không tải được cảnh báo. {(error as Error).message} <button type="button" className="dashboard-inline-action" onClick={() => refetch()}>Thử lại</button></div> : <>
              <div className="dashboard-alert-primary"><strong className={firing == null ? 'is-unavailable' : undefined}>{firing ?? 'Chưa có dữ liệu'}</strong>{firing != null && <span>cảnh báo</span>}</div>
              <p className="dashboard-alert-context">Cảnh báo là tín hiệu kỹ thuật; nhiều cảnh báo có thể liên quan đến một sự cố.</p>
              <div className="dashboard-alert-breakdown"><span>Nghiêm trọng <strong>{critical ?? 'Chưa có dữ liệu'}</strong></span><span>Mức cảnh báo <strong>{warning ?? 'Chưa có dữ liệu'}</strong></span></div>
              </>}
              <Link className="dashboard-panel-action" to="/alerts?status=FIRING">Xem cảnh báo <ArrowUpRight size={16} /></Link>
            </section>
          </div>

      <section className="dashboard-telemetry" aria-label="Hạ tầng giao thông">
        <div className="dashboard-section-head">
          <div>
            <div className="dashboard-surface-heading"><span className="dashboard-overline">Hiện trường</span><h2>Hạ tầng giao thông</h2></div>
            <p className="subtle">Sức khỏe camera, cảm biến và tủ kỹ thuật theo tuyến; dự báo sự cố từ xu hướng telemetry.</p>
          </div>
        </div>

        {lokiDown && (
          <StatePanel
            state="unavailable"
            title="Nguồn telemetry không khả dụng"
            description="Loki đang mất kết nối. Nhật ký tập trung tạm thời không quan sát được."
          />
        )}

        <div className="dashboard-nav-tabs" aria-label="Khám phá telemetry">
          <button
            type="button"
            className={`dashboard-nav-btn ${activeTab === 'its' ? 'is-active' : ''}`}
            onClick={() => setActiveTab('its')}
          >
            Tổng quan ITS
          </button>
          <button
            type="button"
            className={`dashboard-nav-btn ${activeTab === 'promql' ? 'is-active' : ''}`}
            onClick={() => setActiveTab('promql')}
          >
            PromQL
          </button>
          <button
            type="button"
            className={`dashboard-nav-btn ${activeTab === 'logs' ? 'is-active' : ''}`}
            onClick={() => setActiveTab('logs')}
          >
            Nhật ký Loki{loki?.stream_count != null ? ` (${loki.stream_count})` : ''}
          </button>
        </div>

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
                corridors={corridors}
                corridorId={corridorId}
                onSelectCorridor={setCorridorId}
              />
            ) : (
              <p className="dashboard-availability" role="status">Đang tải hạ tầng giao thông…</p>
            )
          )}

          {activeTab === 'promql' && (
            <div className="overview-stack">
              <div className="dashboard-field dashboard-field-inline">
                <label htmlFor="time-range-select">Khoảng thời gian</label>
                <select
                  id="time-range-select"
                  className="select"
                  value={timeRangeMinutes}
                  onChange={(event) => setTimeRangeMinutes(Number(event.target.value))}
                >
                  <option value={5}>5 phút gần nhất</option>
                  <option value={15}>15 phút gần nhất</option>
                  <option value={30}>30 phút gần nhất</option>
                  <option value={60}>1 giờ gần nhất</option>
                  <option value={360}>6 giờ gần nhất</option>
                  <option value={1440}>24 giờ gần nhất</option>
                </select>
              </div>
              <MetricExplorerView timeRangeMinutes={timeRangeMinutes} />
            </div>
          )}

          {activeTab === 'logs' && <LokiLogExplorerView activeServices={loki?.active_services || []} />}
        </div>
      </section>
    </div>
  );
};

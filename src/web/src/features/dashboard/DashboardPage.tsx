import React, { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { ArrowUpRight, RotateCw } from 'lucide-react';
import { PageHeader } from '../../components/PageHeader';
import { StatePanel } from '../../components/StatePanel';
import { Toolbar } from '../../components/Toolbar';
import { fetchDashboardOverview } from './api';
import { fetchIncidentSummary, incidentKeys } from '../incidents/api';
import { fetchLabApplications } from '../lab/api';
import { GoldenSignalsPanel } from './GoldenSignalsPanel';
import { ServiceMatrixView } from './ServiceMatrixView';
import { MetricExplorerView } from './MetricExplorerView';
import { LokiLogExplorerView } from './LokiLogExplorerView';
import './dashboard.css';

export const DashboardPage: React.FC = () => {
  const [activeTab, setActiveTab] = useState<'overview' | 'promql' | 'logs'>('overview');
  const [timeRangeMinutes, setTimeRangeMinutes] = useState<number>(15);
  const [refreshInterval, setRefreshInterval] = useState<number>(10000);
  const [applicationId, setApplicationId] = useState<string>('hotel-reservation');

  const { data: applicationsData } = useQuery({
    queryKey: ['lab-applications'],
    queryFn: fetchLabApplications,
  });
  const selectedApplication = applicationsData?.items.find(
    (application) => application.application_id === applicationId,
  );

  const { data: incidentSummary, isPending: incidentsPending, isError: incidentsError, refetch: refetchIncidents } = useQuery({
    queryKey: incidentKeys.summary(),
    queryFn: fetchIncidentSummary,
    refetchInterval: refreshInterval || false,
  });

  const { data, isPending, isFetching, isError, error, refetch } = useQuery({
    queryKey: ['dashboard', 'overview', applicationId, selectedApplication?.telemetry_source],
    queryFn: () =>
      fetchDashboardOverview({
        applicationId,
        sourceId: selectedApplication?.telemetry_source || 'aiopslab-cluster',
      }),
    refetchInterval: refreshInterval || false,
  });

  const goldenSignals = data?.golden_signals;
  const targets = data?.targets?.items || [];
  const services = data?.services || [];
  const alertsSummary = data?.alerts_summary;
  const loki = data?.loki;

  const firing = alertsSummary?.firing;
  const critical = alertsSummary?.critical;
  const warning = alertsSummary?.warning;
  const openIncidents = incidentSummary?.open_count;
  const criticalIncidents = incidentSummary?.critical_count;
  const recoveryPendingIncidents = incidentSummary?.recovery_pending_count;
  const lokiDown = Boolean(loki && loki.status.toUpperCase() !== 'UP');

  const updatedTimeStr = data?.timestamp
    ? new Date(data.timestamp).toLocaleTimeString('vi-VN', { hour: '2-digit', minute: '2-digit', hour12: false })
    : null;

  return (
    <div className="dashboard-page">
      <PageHeader
        eyebrow="Vận hành"
        title="Tổng quan vận hành"
        description="Sự cố toàn hệ thống; cảnh báo và telemetry theo ứng dụng đang chọn."
        actions={
          <div className="dashboard-header-actions">
          <span className="dashboard-updated">{updatedTimeStr ? `Dữ liệu lúc ${updatedTimeStr}` : 'Chưa có thời điểm cập nhật'}</span>
          <button
            type="button"
            className="button button-icon"
            onClick={() => { refetch(); refetchIncidents(); }}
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
            <label htmlFor="application-select">Ứng dụng</label>
            <select
              id="application-select"
              aria-label="Ứng dụng"
              className="select"
              value={applicationId}
              onChange={(event) => setApplicationId(event.target.value)}
            >
              {(applicationsData?.items || []).map((application) => (
                <option key={application.application_id} value={application.application_id}>
                  {application.display_name}
                </option>
              ))}
            </select>
          </div>
          <div className="dashboard-field">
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
                  </div>
                </>}
              <Link className="dashboard-panel-action" to="/">Mở hàng đợi sự cố <ArrowUpRight size={16} /></Link>
            </section>

            <section className="dashboard-alerts" aria-label="Cảnh báo kỹ thuật">
              <div className="dashboard-surface-heading"><span className="dashboard-overline">Ứng dụng đang chọn</span><h2>Cảnh báo đang phát</h2></div>
              {isPending ? <p className="dashboard-availability" role="status">Đang tải cảnh báo…</p> : isError ? <div className="dashboard-availability" role="alert">Không tải được cảnh báo. {(error as Error).message} <button type="button" className="dashboard-inline-action" onClick={() => refetch()}>Thử lại</button></div> : <>
              <div className="dashboard-alert-primary"><strong className={firing == null ? 'is-unavailable' : undefined}>{firing ?? 'Chưa có dữ liệu'}</strong>{firing != null && <span>cảnh báo</span>}</div>
              <p className="dashboard-alert-context">Cảnh báo là tín hiệu kỹ thuật; nhiều cảnh báo có thể liên quan đến một sự cố.</p>
              <div className="dashboard-alert-breakdown"><span>Nghiêm trọng <strong>{critical ?? 'Chưa có dữ liệu'}</strong></span><span>Mức cảnh báo <strong>{warning ?? 'Chưa có dữ liệu'}</strong></span></div>
              </>}
              <Link className="dashboard-panel-action" to="/alerts?status=FIRING">Xem cảnh báo <ArrowUpRight size={16} /></Link>
            </section>
          </div>

      <section className="dashboard-telemetry" aria-label="Tín hiệu telemetry">
        <div className="dashboard-section-head">
          <div>
            <div className="dashboard-surface-heading"><span className="dashboard-overline">Ứng dụng đang chọn</span><h2>Tín hiệu hệ thống</h2></div>
            <p className="subtle">Giá trị hiện tại và diễn biến trong khoảng thời gian đã chọn.</p>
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
            className={`dashboard-nav-btn ${activeTab === 'overview' ? 'is-active' : ''}`}
            onClick={() => setActiveTab('overview')}
          >
            Số liệu & dịch vụ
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
          {activeTab === 'overview' && data && (
            <div className="overview-stack">
              <GoldenSignalsPanel
                currentSignals={goldenSignals}
                timeRangeMinutes={timeRangeMinutes}
                applicationId={applicationId}
                sourceId={selectedApplication?.telemetry_source || 'aiopslab-cluster'}
                refreshInterval={refreshInterval}
              />
              <ServiceMatrixView services={services} targets={targets} />
            </div>
          )}

          {activeTab === 'promql' && <MetricExplorerView timeRangeMinutes={timeRangeMinutes} />}

          {activeTab === 'logs' && <LokiLogExplorerView activeServices={loki?.active_services || []} />}
        </div>
      </section>
    </div>
  );
};

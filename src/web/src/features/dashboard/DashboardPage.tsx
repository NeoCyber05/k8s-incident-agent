import React, { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { RotateCw } from 'lucide-react';
import { PageHeader } from '../../components/PageHeader';
import { StatePanel } from '../../components/StatePanel';
import { StatusBadge } from '../../components/StatusBadge';
import { StatusSummary, type StatusSummaryItem } from '../../components/StatusSummary';
import { Toolbar } from '../../components/Toolbar';
import { fetchDashboardOverview } from './api';
import { fetchLabApplications } from '../lab/api';
import { GoldenSignalsPanel } from './GoldenSignalsPanel';
import { ServiceMatrixView } from './ServiceMatrixView';
import { MetricExplorerView } from './MetricExplorerView';
import { LokiLogExplorerView } from './LokiLogExplorerView';
import './dashboard.css';

function formatCount(value: number | undefined): string {
  if (value == null || Number.isNaN(value)) return '0';
  return String(value);
}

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

  const firing = alertsSummary?.firing ?? 0;
  const critical = alertsSummary?.critical ?? 0;
  const warning = alertsSummary?.warning ?? 0;
  const isQuiet = !isPending && !isError && firing === 0 && critical === 0 && warning === 0;
  const lokiDown = Boolean(loki && loki.status.toUpperCase() !== 'UP');

  const summaryItems: StatusSummaryItem[] = [
    {
      label: 'Đang xảy ra',
      value: (
        <Link to="/?status=FIRING" aria-label={`${formatCount(alertsSummary?.firing)} sự cố đang xảy ra`}>
          {formatCount(alertsSummary?.firing)}
        </Link>
      ),
    },
    {
      label: 'Nghiêm trọng',
      value: (
        <Link to="/?severity=critical&status=FIRING" aria-label={`${formatCount(alertsSummary?.critical)} sự cố mức nghiêm trọng`}>
          {formatCount(alertsSummary?.critical)}
        </Link>
      ),
    },
    {
      label: 'Cảnh báo',
      value: (
        <Link to="/?severity=warning&status=FIRING" aria-label={`${formatCount(alertsSummary?.warning)} sự cố cảnh báo`}>
          {formatCount(alertsSummary?.warning)}
        </Link>
      ),
    },
  ];

  if (loki) {
    const lokiUp = loki.status.toUpperCase() === 'UP';
    summaryItems.push({
      label: 'Telemetry Loki',
      value: <StatusBadge tone={lokiUp ? 'success' : 'danger'}>{lokiUp ? 'Hoạt động' : 'Mất kết nối'}</StatusBadge>,
    });
  }

  return (
    <div className="dashboard-page">
      <PageHeader
        eyebrow="Vận hành"
        title="Tổng quan vận hành"
        description="Áp lực sự cố và sức khỏe telemetry trước, khám phá số liệu sau. Không phải tường thẻ KPI."
        actions={
          <button
            type="button"
            className="button button-icon"
            onClick={() => refetch()}
            disabled={isFetching}
            aria-label="Làm mới tổng quan"
          >
            <RotateCw size={15} className={isFetching ? 'is-spinning' : ''} />
          </button>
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

      {isPending && (
        <StatePanel
          state="loading"
          title="Đang đồng bộ tín hiệu"
          description="Đang tải tổng quan vận hành từ hệ thống quan sát."
        />
      )}

      {isError && (
        <StatePanel
          state="error"
          title="Lỗi tải tổng quan vận hành"
          description={(error as Error).message}
          action={
            <button type="button" className="button" onClick={() => refetch()}>
              Thử lại
            </button>
          }
        />
      )}

      {!isPending && !isError && (
        <>
          <section aria-label="Tóm tắt vận hành">
            <StatusSummary items={summaryItems} />
          </section>

          <section className="dashboard-pressure" aria-label="Áp lực sự cố">
            <div className="dashboard-section-head">
              <div>
                <h2>Áp lực sự cố</h2>
                <p className="subtle">Phân bố mức độ từ tổng quan cảnh báo. Không tạo hàng sự cố khi API không trả danh sách.</p>
              </div>
              <Link className="dashboard-critical-link" to="/?severity=critical&status=FIRING">
                Xem sự cố nghiêm trọng
              </Link>
            </div>

            {isQuiet ? (
              <StatePanel
                state="empty"
                title="Không có sự cố ưu tiên"
                description="Hệ thống đang yên tĩnh. Không có cảnh báo đang xảy ra."
              />
            ) : (
              <dl className="pressure-counts">
                <div className="pressure-count" data-tone="danger">
                  <dt>Nghiêm trọng</dt>
                  <dd>{formatCount(critical)}</dd>
                </div>
                <div className="pressure-count" data-tone="warning">
                  <dt>Cảnh báo</dt>
                  <dd>{formatCount(warning)}</dd>
                </div>
                <div className="pressure-count" data-tone="info">
                  <dt>Đang xảy ra</dt>
                  <dd>{formatCount(firing)}</dd>
                </div>
              </dl>
            )}
          </section>
        </>
      )}

      <section className="dashboard-telemetry" aria-label="Tín hiệu telemetry">
        <div className="dashboard-section-head">
          <div>
            <h2>Tín hiệu telemetry</h2>
            <p className="subtle">Khám phá số liệu, dịch vụ scrape, PromQL và nhật ký sau phần tổng quan.</p>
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

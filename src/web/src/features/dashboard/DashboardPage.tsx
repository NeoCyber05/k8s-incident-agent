import React, { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import {
  Activity,
  AlertOctagon,
  CheckCircle2,
  ExternalLink,
  Layers,
  Radio,
  RotateCw,
  Terminal,
  Zap,
} from 'lucide-react';
import { fetchDashboardOverview } from './api';
import { fetchLabApplications } from '../lab/api';
import { GoldenSignalsPanel } from './GoldenSignalsPanel';
import { ServiceMatrixView } from './ServiceMatrixView';
import { MetricExplorerView } from './MetricExplorerView';
import { LokiLogExplorerView } from './LokiLogExplorerView';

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
    (application) => application.application_id === applicationId
  );

  const { data, isFetching, refetch } = useQuery({
    queryKey: ['dashboard', 'overview', applicationId, selectedApplication?.telemetry_source],
    queryFn: () => fetchDashboardOverview({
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

  return (
    <div className="dashboard-container" aria-label="SRE Observability Dashboard">
      {/* Top Banner & Masthead */}
      <section className="panel dashboard-lead-panel">
        <div className="dashboard-header-row">
          <div className="dashboard-title-block">
            <div className="dashboard-icon-wrap">
              <Activity size={22} className="text-accent" />
            </div>
            <div>
              <h2>Observability Dashboard</h2>
              <p className="subtle">
                Real-time system telemetry: metrics, scrape targets, PromQL studio, and log streams
              </p>
            </div>
          </div>

          <div className="dashboard-controls-cluster">
            <div className="control-group">
              <label htmlFor="application-select" className="control-label">Ứng dụng:</label>
              <select
                id="application-select"
                aria-label="Ứng dụng"
                className="select select-sm"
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
            {/* Time range selector */}
            <div className="control-group">
              <label htmlFor="time-range-select" className="control-label">
                Time range:
              </label>
              <select
                id="time-range-select"
                className="select select-sm"
                value={timeRangeMinutes}
                onChange={(e) => setTimeRangeMinutes(Number(e.target.value))}
              >
                <option value={5}>Last 5m</option>
                <option value={15}>Last 15m</option>
                <option value={30}>Last 30m</option>
                <option value={60}>Last 1h</option>
                <option value={360}>Last 6h</option>
                <option value={1440}>Last 24h</option>
              </select>
            </div>

            {/* Auto refresh selector */}
            <div className="control-group">
              <label htmlFor="refresh-select" className="control-label">
                Auto refresh:
              </label>
              <select
                id="refresh-select"
                className="select select-sm"
                value={refreshInterval}
                onChange={(e) => setRefreshInterval(Number(e.target.value))}
              >
                <option value={0}>Off</option>
                <option value={5000}>Every 5s</option>
                <option value={10000}>Every 10s</option>
                <option value={30000}>Every 30s</option>
              </select>
            </div>

            <button
              type="button"
              className="button button-sm"
              onClick={() => refetch()}
              disabled={isFetching}
            >
              <RotateCw size={13} className={isFetching ? 'is-spinning' : ''} />
              <span>{isFetching ? 'Refreshing…' : 'Refresh'}</span>
            </button>
          </div>
        </div>

        {/* Top KPI Triage Strip */}
        <div className="dashboard-kpi-strip">
          <div className="kpi-box">
            <span className="kpi-label">Monitored Services</span>
            <div className="kpi-val-row">
              <span className="kpi-number text-success">
                {services.filter((s) => s.status === 'UP').length} / {services.length}
              </span>
              <CheckCircle2 size={15} className="text-success" />
            </div>
            <span className="kpi-sub subtle">All components UP</span>
          </div>

          <div className="kpi-box">
            <span className="kpi-label">Throughput (RPS)</span>
            <div className="kpi-val-row">
              <span className="kpi-number text-accent">
                {goldenSignals?.request_rate_rps?.toFixed(2) || '0.00'}
              </span>
              <Zap size={15} className="text-accent" />
            </div>
            <span className="kpi-sub subtle">req/sec across endpoints</span>
          </div>

          <div className="kpi-box">
            <span className="kpi-label">5xx Error Ratio</span>
            <div className="kpi-val-row">
              <span
                className={`kpi-number ${
                  goldenSignals && goldenSignals.error_rate_percent > 0
                    ? 'text-danger'
                    : 'text-success'
                }`}
              >
                {goldenSignals?.error_rate_percent?.toFixed(2) || '0.00'}%
              </span>
              <AlertOctagon
                size={15}
                className={
                  goldenSignals && goldenSignals.error_rate_percent > 0
                    ? 'text-danger'
                    : 'text-success'
                }
              />
            </div>
            <span className="kpi-sub subtle">Server error rate</span>
          </div>

          <div className="kpi-box">
            <span className="kpi-label">p95 Latency</span>
            <div className="kpi-val-row">
              <span className="kpi-number">
                {goldenSignals?.p95_latency_ms?.toFixed(1) || '0.0'} ms
              </span>
              <Activity size={15} className="text-muted" />
            </div>
            <span className="kpi-sub subtle">p95 response time</span>
          </div>

          <div className="kpi-box">
            <span className="kpi-label">Prometheus Targets</span>
            <div className="kpi-val-row">
              <span className="kpi-number text-success">
                {data?.targets?.up_count || 0} / {data?.targets?.total_count || 0}
              </span>
              <Radio size={15} className="text-success is-pulse" />
            </div>
            <span className="kpi-sub subtle">Active scrape targets</span>
          </div>

          <div className="kpi-box">
            <span className="kpi-label">Active Incidents</span>
            <div className="kpi-val-row">
              <span
                className={`kpi-number ${
                  alertsSummary && alertsSummary.firing > 0 ? 'text-warning' : 'text-success'
                }`}
              >
                {alertsSummary?.firing || 0}
              </span>
              <AlertOctagon
                size={15}
                className={
                  alertsSummary && alertsSummary.firing > 0 ? 'text-warning' : 'text-success'
                }
              />
            </div>
            <span className="kpi-sub subtle">
              {alertsSummary?.critical || 0} critical · {alertsSummary?.warning || 0} warning
            </span>
          </div>
        </div>

        {/* Native Observability Gateway Links */}
        <div className="dashboard-gateways">
          <span className="subtle" style={{ fontSize: 11 }}>
            Telemetry gateways:
          </span>
          <a
            href="http://localhost:9090"
            target="_blank"
            rel="noreferrer"
            className="gateway-chip"
          >
            <Radio size={12} />
            <span>Prometheus UI (9090)</span>
            <ExternalLink size={10} />
          </a>
          <a
            href="http://localhost:9093"
            target="_blank"
            rel="noreferrer"
            className="gateway-chip"
          >
            <AlertOctagon size={12} />
            <span>Alertmanager (9093)</span>
            <ExternalLink size={10} />
          </a>
          <a
            href="http://localhost:3100/ready"
            target="_blank"
            rel="noreferrer"
            className="gateway-chip"
          >
            <Terminal size={12} />
            <span>Loki Engine (3100)</span>
            <ExternalLink size={10} />
          </a>
        </div>
      </section>

      {/* Main Section Navigation Tabs */}
      <div className="dashboard-nav-tabs">
        <button
          type="button"
          className={`dashboard-nav-btn ${activeTab === 'overview' ? 'is-active' : ''}`}
          onClick={() => setActiveTab('overview')}
        >
          <Zap size={14} />
          <span>Metrics & Services</span>
        </button>

        <button
          type="button"
          className={`dashboard-nav-btn ${activeTab === 'promql' ? 'is-active' : ''}`}
          onClick={() => setActiveTab('promql')}
        >
          <Terminal size={14} />
          <span>PromQL Studio</span>
        </button>

        <button
          type="button"
          className={`dashboard-nav-btn ${activeTab === 'logs' ? 'is-active' : ''}`}
          onClick={() => setActiveTab('logs')}
        >
          <Layers size={14} />
          <span>Loki Logs ({loki?.stream_count || 0} streams)</span>
        </button>
      </div>

      {/* Tab Panels */}
      <div className="dashboard-tab-content">
        {activeTab === 'overview' && (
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

        {activeTab === 'promql' && (
          <MetricExplorerView timeRangeMinutes={timeRangeMinutes} />
        )}

        {activeTab === 'logs' && (
          <LokiLogExplorerView activeServices={loki?.active_services || []} />
        )}
      </div>
    </div>
  );
};

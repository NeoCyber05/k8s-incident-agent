import React from 'react';
import { useQuery } from '@tanstack/react-query';
import { Activity, AlertTriangle, TrendingUp } from 'lucide-react';
import { fetchTelemetryQueryRange } from '../dashboard/api';
import { MetricTimeSeriesChart } from '../dashboard/MetricTimeSeriesChart';

interface IncidentMetricsViewerProps {
  service: string;
  startsAt: string;
  endsAt?: string | null;
}

export const IncidentMetricsViewer: React.FC<IncidentMetricsViewerProps> = ({
  service,
  startsAt,
  endsAt,
}) => {
  const startEpoch = Math.floor(new Date(startsAt).getTime() / 1000) - 10 * 60; // 10m before alert
  const endEpoch = endsAt
    ? Math.floor(new Date(endsAt).getTime() / 1000) + 5 * 60
    : Math.floor(Date.now() / 1000) + 2 * 60;

  // Query 5xx error rate
  const errorRateQuery = useQuery({
    queryKey: ['incident-metrics', 'error-rate', service, startEpoch, endEpoch],
    queryFn: () =>
      fetchTelemetryQueryRange({
        query: `sum(rate(http_requests_total{service="${service}",status=~"5.."}[1m]))`,
        start: startEpoch,
        end: endEpoch,
        step: '15s',
      }),
    enabled: !!service,
  });

  // Query total request throughput
  const throughputQuery = useQuery({
    queryKey: ['incident-metrics', 'throughput', service, startEpoch, endEpoch],
    queryFn: () =>
      fetchTelemetryQueryRange({
        query: `sum(rate(http_requests_total{service="${service}"}[1m]))`,
        start: startEpoch,
        end: endEpoch,
        step: '15s',
      }),
    enabled: !!service,
  });

  return (
    <section className="incident-metrics-panel" aria-label="Incident Telemetry Metrics">
      <div className="section-title-row">
        <div>
          <h4>Incident Metrics</h4>
          <p className="subtle">
            Prometheus telemetry during the incident window for service{' '}
            <strong className="mono">{service}</strong>
          </p>
        </div>
        <div className="telemetry-badge-pill">
          <Activity size={13} className="text-accent is-pulse" />
          <span>Incident Window</span>
        </div>
      </div>

      <div className="incident-metrics-grid">
        <div className="metric-preview-card">
          <div className="metric-preview-header">
            <AlertTriangle size={14} className="text-danger" />
            <strong>HTTP 5xx Error Rate</strong>
          </div>
          <MetricTimeSeriesChart
            series={errorRateQuery.data?.result || []}
            unit="req/s"
            color="#d4865e"
            height={150}
          />
        </div>

        <div className="metric-preview-card">
          <div className="metric-preview-header">
            <TrendingUp size={14} className="text-accent" />
            <strong>Request Throughput</strong>
          </div>
          <MetricTimeSeriesChart
            series={throughputQuery.data?.result || []}
            unit="req/s"
            color="#79a9c2"
            height={150}
          />
        </div>
      </div>
    </section>
  );
};
